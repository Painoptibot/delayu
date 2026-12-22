import io
from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import PrintTemplate, Subsystem
from delayu.models_property import (
    PropertyImportBatch,
    PropertyObject,
    PropertyPrevRecordCase,
    PropertyRight,
    PropertySubject,
)
from delayu.services import property_prev_records as prev
from delayu.services.docx_render import TemplateError, placeholders, render_docx
from delayu.services.object_registry import global_search
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def _docx(paragraphs, table_rows=None):
    from docx import Document

    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if table_rows:
        table = doc.add_table(rows=0, cols=len(table_rows[0]))
        for cells in table_rows:
            row = table.add_row().cells
            for i, text in enumerate(cells):
                row[i].text = text
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _text(content):
    from docx import Document

    doc = Document(io.BytesIO(content))
    paras = [p.text for p in doc.paragraphs]
    cells = [[c.text for c in row.cells] for t in doc.tables for row in t.rows]
    return paras, cells


# --- генератор документов ---------------------------------------------------

def test_docx_render_placeholders_loops_conditions():
    source = _docx(
        [
            "Договор № {{ c.number }} от {{ c.day|date }}",
            "Сумма {{ c.amount|money }} руб., {{ c.name|upper }}",
            "{% if c.show %}",
            "Видимый блок",
            "{% endif %}",
            "{% if not c.show %}",
            "Скрытый блок",
            "{% endif %}",
            "Итог{% if c.extra %}: {{ c.extra }}{% endif %}.",
        ],
        [["Номер", "Сумма"], ["{% for p in items %}{{ p.n }}", "{{ p.sum|money }}"]],
    )
    out = render_docx(source, {
        "c": {"number": "17", "day": date(2026, 1, 5), "amount": "1234567.5", "name": "ромашка", "show": True, "extra": ""},
        "items": [{"n": 1, "sum": 10}, {"n": 2, "sum": 20.5}],
    })
    paras, cells = _text(out)
    assert paras[0] == "Договор № 17 от 05.01.2026"
    assert paras[1] == "Сумма 1 234 567,50 руб., РОМАШКА"
    assert "Видимый блок" in paras and "Скрытый блок" not in paras
    assert "Итог." in paras
    assert cells == [["Номер", "Сумма"], ["1", "10,00"], ["2", "20,50"]]
    assert placeholders(source) == ["c.amount", "c.day", "c.extra", "c.name", "c.number", "items", "p.n", "p.sum"]


def test_docx_render_does_not_call_methods_and_checks_blocks():
    class Obj:
        secret = "s"

        def delete(self):
            raise AssertionError("method called")

    out = render_docx(_docx(["{{ o.delete }}|{{ o._secret }}|{{ o.secret }}"]), {"o": Obj()})
    assert _text(out)[0][0] == "||s"
    with pytest.raises(TemplateError):
        render_docx(_docx(["{% if x %}", "a"]), {})


def test_custom_template_overrides_builtin(client, demo):
    tpl = PrintTemplate.objects.get(subsystem=demo, code="property_extract")
    tpl.template_file.save("custom.docx", ContentFile(_docx(["СВОЯ ФОРМА {{ number }}", "{{ rows.0.label }}"])), save=True)
    login(client, "prop_registry")
    premise = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")
    client.post(reverse("property-object-extract", args=[premise.pk]), {"on_date": "2025-06-01"})
    resp = client.get(reverse("property-extract-download", args=[premise.extracts.latest("pk").pk]))
    paras, _ = _text(b"".join(resp.streaming_content))
    assert paras[0].startswith("СВОЯ ФОРМА В-")
    assert paras[1] == "Реестровый номер"


def test_seed_creates_print_templates(demo):
    codes = set(PrintTemplate.objects.filter(subsystem=demo, code__startswith="prev518").values_list("code", flat=True))
    assert {"prev518_decision", "prev518_notice", "prev518_rosreestr", "prev518_inspection", "prev518_summary"} <= codes
    assert PrintTemplate.objects.get(subsystem=demo, code="property_extract").template_file


# --- импорт XLSX ------------------------------------------------------------

def _xlsx(rows):
    from openpyxl import Workbook

    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    buf.name = "import.xlsx"
    return buf


HEADER = ["Вид объекта", "Наименование", "Адрес", "Кадастровый номер", "Площадь, кв. м", "Дата включения в реестр",
          "В казне", "ИНН правообладателя", "Наименование правообладателя", "Вид права", "Балансовая стоимость, руб.",
          "Ключ в ПК SAUMI", "Этажность", "Категория земель"]


def test_import_template_downloads(client, demo):
    from openpyxl import load_workbook

    login(client, "prop_registry")
    resp = client.get(reverse("property-import-template"))
    ws = load_workbook(io.BytesIO(resp.content)).active
    assert ws["A1"].value == "Вид объекта"
    assert ws["A2"].value == "Здание"


def test_import_preview_and_apply(client, demo):
    login(client, "prop_registry")
    upload = _xlsx([
        HEADER,
        ["Здание", "Здание детсада", "ул. Садовая, 1", "23:43:0000020:1", "1250,5", "01.02.2020", "нет",
         "2310900099", "МБДОУ «Детсад-Демо»", "Оперативное управление", 1500000, "S-1", 2, ""],
        ["Земельный участок", "Участок", "ул. Садовая, 1", "23:43:0000020:2", 3000, date(2020, 2, 1), "да",
         "", "", "", "", "S-2", "", "Земли населённых пунктов"],
        ["Ракета", "Нечто", "", "", "", "01.02.2020", "", "", "", "", "", "S-3", "", ""],
        ["Помещение", "Дубль", "", "23:43:0000001:101", "", "01.02.2020", "", "", "", "", "", "S-4", "", ""],
        ["Помещение", "Повтор", "", "23:43:0000020:1", "", "", "", "2310900099", "", "", "", "S-5", "", ""],
    ])
    resp = client.post(reverse("property-import"), {"file": upload})
    assert resp.status_code == 302, resp.context["form"].errors
    batch = PropertyImportBatch.objects.get()
    assert (batch.total, batch.valid) == (5, 2)
    errors = {r["row"]: " ".join(r["errors"]) for r in batch.rows}
    assert "Неизвестный вид" in errors[4]
    assert "уже в реестре" in errors[5]
    assert "повторяется в файле" in errors[6] and "дата включения" in errors[6]
    assert "будет добавлен" in batch.rows[0]["warnings"][0]

    resp = client.get(reverse("property-import-detail", args=[batch.pk]))
    assert resp.status_code == 200
    resp = client.post(reverse("property-import-detail", args=[batch.pk]), {"action": "apply", "rows": ["2", "3", "4"]})
    assert resp.status_code == 302
    batch.refresh_from_db()
    assert batch.applied == 2 and batch.status == PropertyImportBatch.Status.APPLIED
    kg = PropertyObject.objects.get(subsystem=demo, legacy_id="S-1")
    assert kg.attrs == {"floors": 2}
    assert str(kg.area) == "1250.50"
    assert kg.holder.name == "МБДОУ «Детсад-Демо»"
    assert kg.rights.get().kind == PropertyRight.Kind.OPERATIVE
    assert kg.values.get().amount == 1500000
    land = PropertyObject.objects.get(subsystem=demo, legacy_id="S-2")
    assert land.in_treasury and land.attrs["category"] == "settlements"
    resp = client.post(reverse("property-import-detail", args=[batch.pk]), {"action": "apply", "rows": ["2"]})
    assert PropertyObject.objects.filter(legacy_id="S-1").count() == 1


def test_import_rejects_bad_file_and_viewer(client, demo):
    login(client, "prop_registry")
    bad = io.BytesIO(b"not excel")
    bad.name = "x.xlsx"
    resp = client.post(reverse("property-import"), {"file": bad})
    assert resp.status_code == 200 and "Не удалось прочитать" in str(resp.context["form"].errors)
    login(client, "prop_viewer")
    assert client.get(reverse("property-import")).status_code == 403


# --- глобальный поиск -------------------------------------------------------

def test_global_search_in_property_contour(demo):
    registry = User.objects.get(username="prop_registry")
    hits = global_search(demo, "23:43:0000001:2001", user=registry)
    assert hits[0]["type"] == "property_object" and hits[0]["url_name"] == "property-object-detail"
    hits = global_search(demo, "2310900002", user=registry)
    assert any(h["type"] == "property_subject" for h in hits)
    hits = global_search(demo, "518-2026", user=registry)
    assert any(h["type"] == "property_prev_case" for h in hits)
    holder = User.objects.get(username="prop_holder")
    assert global_search(demo, "школ", user=holder) == []


def test_global_search_finds_person_by_inn(demo):
    viewer = User.objects.get(username="prop_viewer")
    hits = global_search(demo, "231000000019", user=viewer)
    assert [h["title"] for h in hits if h["type"] == "property_subject"] == ["Иванов Иван Иванович (ИНН 231000000019)"]


# --- история реквизитов субъекта -------------------------------------------

def test_subject_requisite_history(client, demo):
    login(client, "prop_registry")
    subject = PropertySubject.objects.get(subsystem=demo, inn="2310900002")
    resp = client.get(reverse("property-subject-edit", args=[subject.pk]))
    form = resp.context["form"]
    data = {k: ("" if v is None else v) for k, v in form.initial.items() if k in form.fields}
    data = {k: v for k, v in data.items() if v is not False}
    data.update({"name": "МУП «Демо-Свет»", "is_active": "on", "effective_date": "2026-10-01", "change_note": "Переименование"})
    resp = client.post(reverse("property-subject-edit", args=[subject.pk]), data)
    assert resp.status_code == 302, resp.context["form"].errors
    version = subject.versions.get()
    assert version.data["name"] == "МУП «Демо-Горсвет»"
    assert version.changed_fields == ["name"]
    assert version.valid_to == date(2026, 10, 1)
    resp = client.get(reverse("property-subject-detail", args=[subject.pk]))
    change = resp.context["history_rows"][0]["changes"][0]
    assert (change["old"], change["new"]) == ("МУП «Демо-Горсвет»", "МУП «Демо-Свет»")
    client.post(reverse("property-subject-edit", args=[subject.pk]), data)
    assert subject.versions.count() == 1


# --- 518-ФЗ -----------------------------------------------------------------

def test_prev_record_full_flow(demo):
    citizen = PropertySubject.objects.get(subsystem=demo, inn="231000000019")
    case = prev.open_case(demo, cadastral_number="23:43:0000011:1", object_kind="land", identified_at=date(2026, 1, 10))
    assert case.number.startswith("518-2026-")
    prev.advance(case, day=date(2026, 1, 15))
    with pytest.raises(prev.PrevRecordError, match="правообладателя"):
        prev.advance(case, day=date(2026, 1, 20))
    case.candidate = citizen
    case.save()
    prev.advance(case, day=date(2026, 1, 20))
    assert case.objection_deadline == date(2026, 3, 6)
    with pytest.raises(prev.PrevRecordError, match="срока возражений"):
        prev.advance(case, day=date(2026, 3, 6), decision_number="1")
    with pytest.raises(prev.PrevRecordError, match="номер решения"):
        prev.advance(case, day=date(2026, 3, 7))
    prev.advance(case, day=date(2026, 3, 7), decision_number="45-р")
    prev.advance(case, day=date(2026, 3, 10))
    prev.advance(case, day=date(2026, 4, 1))
    assert case.stage == PropertyPrevRecordCase.Stage.CLOSED and case.result == "holder"
    assert case.events.count() == 6
    with pytest.raises(prev.PrevRecordError):
        prev.advance(case, day=date(2026, 4, 2))


def test_prev_record_close_rules(demo):
    land = prev.open_case(demo, cadastral_number="23:43:0000011:2", object_kind="land")
    with pytest.raises(prev.PrevRecordError, match="зданий"):
        prev.close_case(land, result="ceased", day=date(2026, 11, 1))
    with pytest.raises(prev.PrevRecordError, match="размещения"):
        prev.close_case(land, result="objection", day=date(2026, 11, 1))
    house = prev.open_case(demo, cadastral_number="23:43:0000011:3", object_kind="building")
    with pytest.raises(prev.PrevRecordError, match="акта осмотра"):
        prev.close_case(house, result="ceased", day=date(2026, 11, 1))
    house.inspection_act_date = date(2026, 10, 30)
    house.save()
    prev.close_case(house, result="ceased", day=date(2026, 11, 1))
    assert house.result == "ceased"


def test_prev_record_views_and_documents(client, demo):
    login(client, "prop_registry")
    resp = client.get(reverse("property-prev-list"))
    assert resp.status_code == 200
    assert resp.context["summary"]["awaiting_decision"] == 1
    resp = client.post(reverse("property-prev-create"), {
        "cadastral_number": "23:43:0000010:501", "object_kind": "land", "identified_at": "2026-11-01",
    })
    assert "уже ведётся дело" in str(resp.context["form"].errors)
    resp = client.post(reverse("property-prev-create"), {
        "cadastral_number": "23:43:0000012:1", "object_kind": "building", "identified_at": "2026-11-01",
    })
    assert resp.status_code == 302
    case = PropertyPrevRecordCase.objects.get(cadastral_number="23:43:0000010:777")
    url = reverse("property-prev-detail", args=[case.pk])
    assert client.get(url).status_code == 200
    resp = client.post(url, {"action": "document", "code": "prev518_decision"})
    paras, _ = _text(b"".join(resp.streaming_content))
    body = "\n".join(paras)
    assert "23:43:0000010:777" in body and "Иванов Иван Иванович" in body and "площадью 84,2 кв. м" in body
    decision_day = max(case.objection_deadline + timedelta(days=1), timezone.localdate())
    resp = client.post(url, {"action": "advance", "day": f"{decision_day:%Y-%m-%d}", "decision_number": "77-р"})
    case.refresh_from_db()
    assert case.stage == "decision" and case.decision_number == "77-р"
    resp = client.get(reverse("property-prev-list"), {"export": "summary"})
    paras, cells = _text(resp.content)
    assert ["Решение принято", "1"] in cells
    resp = client.get(reverse("property-prev-list"), {"export": "xlsx"})
    assert resp.status_code == 200
    login(client, "prop_viewer")
    assert client.post(url, {"action": "advance", "day": "2026-11-12"}).status_code == 403


def test_admin_changelists(client, demo):
    admin = User.objects.create_superuser("prop_su", "su@example.com", "x")
    client.force_login(admin)
    for name in ("propertyobject", "propertysubject", "propertyprevrecordcase", "propertyimportbatch"):
        assert client.get(reverse(f"admin:delayu_{name}_changelist")).status_code == 200, name
    obj = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-school")
    assert client.get(reverse("admin:delayu_propertyobject_change", args=[obj.pk])).status_code == 200

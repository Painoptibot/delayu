import io
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from delayu.models import (
    HolderRequest,
    Notification,
    Organization,
    PropertyAttachment,
    PropertyExtract,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyValue,
    Subsystem,
)
from delayu.services import property_holder as ph
from delayu.services.property_extract import issue_extract
from delayu.services.property_objects import change_object
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
K = HolderRequest.Kind
BASIS = {"kind": "order", "number": "7-ОД", "date": date(2026, 10, 1), "title": "Приказ учреждения"}


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def obj(demo, key):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=f"demo-{key}")


def school(demo):
    return PropertySubject.objects.get(subsystem=demo, inn="2310900001")


def mup(demo):
    return PropertySubject.objects.get(subsystem=demo, inn="2310900002")


def _post_form(client, url, extra):
    """Отправляет форму заявки с текущими значениями полей и правками extra."""
    resp = client.get(url)
    assert resp.status_code == 200
    form = resp.context["form"]
    data = {}
    for name, field in form.fields.items():
        value = form.initial.get(name, field.initial)
        if callable(value):
            value = value()
        if value is None or value is False:
            continue
        data[name] = value.isoformat() if hasattr(value, "isoformat") else value
    data.update(extra)
    query = dict(p.split("=") for p in url.split("?", 1)[1].split("&"))
    data.update(query)
    return client.post(url.split("?")[0], data)


# --- доступ к чужим объектам --------------------------------------------------

def test_holder_sees_only_own_objects(client, demo):
    holder = login(client, "prop_holder")
    own = {o.legacy_id for o in ph.own_objects(demo, ph.holder_subjects(holder.subsystem_memberships.get(subsystem=demo)))}
    assert own == {"demo-land", "demo-school", "demo-bus"}

    page = client.get(reverse("property-cabinet"))
    assert page.status_code == 200
    html = page.content.decode()
    assert obj(demo, "school").reg_number in html and obj(demo, "premise").reg_number not in html
    assert obj(demo, "light").reg_number not in html

    foreign = obj(demo, "premise")
    assert client.get(reverse("property-cabinet-object", args=[foreign.pk])).status_code == 404
    assert client.get(reverse("property-cabinet-object", args=[obj(demo, "school").pk])).status_code == 200
    create = reverse("property-holder-request-create")
    assert client.get(f"{create}?kind=change&object={foreign.pk}").status_code == 404
    assert client.get(f"{create}?kind=value&object={foreign.pk}").status_code == 404
    assert client.post(create, {"kind": "disposal", "object": foreign.pk, "disposal_kind": "write_off",
                                "effective": "2026-10-01", "basis_kind": "order", "basis_number": "1",
                                "basis_date": "2026-10-01"}).status_code == 404
    with pytest.raises(ph.HolderError, match="не закреплён"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=foreign, changes={"name": "Чужое"},
                  effective=date(2026, 10, 1), basis=BASIS)

    xlsx = client.get(reverse("property-cabinet"), {"export": "xlsx"})
    rows = [r[0] for r in load_workbook(io.BytesIO(xlsx.content)).active.iter_rows(min_row=2, values_only=True)]
    assert sorted(rows) == sorted(o.reg_number for o in PropertyObject.objects.filter(legacy_id__in=own))

    resp = client.post(reverse("property-cabinet-extract"), {"ids": [foreign.pk, obj(demo, "school").pk], "on_date": "2026-11-01"})
    extract = PropertyExtract.objects.order_by("-pk").first()
    assert resp.status_code == 302 and list(extract.items.values_list("legacy_id", flat=True)) == ["demo-school"]
    assert client.get(resp["Location"]).status_code == 200
    registry_user = User.objects.get(username="prop_registry")
    other = issue_extract(demo, [foreign], day=date(2026, 11, 1), user=registry_user)
    assert client.get(reverse("property-cabinet-extract-download", args=[other.pk])).status_code == 404

    other_req = ph.submit(demo, registry_user, mup(demo), K.CHANGE, obj=obj(demo, "light"),
                          changes={"purpose": "Освещение улиц"}, effective=date(2026, 10, 1), basis=BASIS)
    assert client.get(reverse("property-holder-request", args=[other_req.pk])).status_code == 404
    assert other_req.number not in client.get(reverse("property-holder-requests")).content.decode()
    assert client.get(reverse("property-registry")).status_code == 403
    assert client.get(reverse("property-object-detail", args=[foreign.pk])).status_code == 403


def test_user_without_linked_holder(client, demo):
    user = User.objects.create_user("holder2", password="x")
    membership = User.objects.get(username="prop_holder").subsystem_memberships.get(subsystem=demo)
    org = Organization.objects.create(subsystem=demo, code="other-holder", name="Иное учреждение")
    user.subsystem_memberships.create(subsystem=demo, organization=org, role=membership.role, is_default=True)
    client.force_login(user)
    page = client.get(reverse("property-cabinet"))
    assert page.status_code == 200 and "не привязана" in page.content.decode() and not page.context["objects"]
    assert client.get(reverse("property-cabinet-object", args=[obj(demo, "school").pk])).status_code == 404
    assert client.get(reverse("property-holder-request-create") + "?kind=new").status_code == 403
    assert client.get(reverse("property-cabinet-values")).status_code == 403


# --- изменение характеристик: было / стало, применение через историю -----------

def test_change_request_applied_through_history(client, demo):
    holder = login(client, "prop_holder")
    building = obj(demo, "school")
    url = f"{reverse('property-holder-request-create')}?kind=change&object={building.pk}"
    resp = _post_form(client, url, {
        "purpose": "Нежилое, образовательное", "attr_wall_material": "Кирпич, утеплённый фасад",
        "effective_date": "2026-09-01", "basis_kind": "order", "basis_number": "52-ОД", "basis_date": "2026-08-30",
        "comment": "Капитальный ремонт фасада",
        "files": [SimpleUploadedFile("akt.pdf", b"%PDF-1.4 akt", content_type="application/pdf")],
    })
    assert resp.status_code == 302, resp.context["form"].errors if resp.context else resp
    req = HolderRequest.objects.get(object=building, kind=K.CHANGE)
    assert req.status == HolderRequest.Status.SUBMITTED and req.number.startswith("ЗБ-")
    assert req.changes == {"purpose": "Нежилое, образовательное", "attrs.wall_material": "Кирпич, утеплённый фасад"}
    assert req.baseline == {"purpose": "Нежилое", "attrs.wall_material": "Кирпич"}
    assert req.files.count() == 1
    reviewers = {u.username for u in ph.reviewers(demo)}
    assert {"prop_enterprises", "prop_admin"} <= reviewers and "prop_holder" not in reviewers
    assert Notification.objects.filter(user__username="prop_enterprises", title__contains=req.number).exists()

    with pytest.raises(ph.HolderError, match="уже есть заявка"):
        ph.submit(demo, holder, school(demo), K.DISPOSAL, obj=building, disposal_kind="write_off",
                  effective=date(2026, 10, 1), basis=BASIS)
    detail = reverse("property-holder-request", args=[req.pk])
    assert client.post(detail, {"action": "accept"}).status_code == 403

    reviewer = login(client, "prop_enterprises")
    page = client.get(detail)
    assert page.status_code == 200 and page.context["can_review"]
    rows = {r["label"]: (r["old"], r["new"]) for r in page.context["rows"]}
    assert rows["Материал стен"] == ("Кирпич", "Кирпич, утеплённый фасад")
    client.post(detail, {"action": "reject", "comment": " "})
    req.refresh_from_db()
    assert req.status == HolderRequest.Status.SUBMITTED

    change_object(building, fields={"purpose": "Нежилое здание"}, attrs={}, effective=date(2026, 10, 1))
    assert ph.diff(req)["stale"]
    page = client.get(detail)
    assert "Сейчас в реестре" in page.content.decode()

    client.post(detail, {"action": "accept", "comment": "Сверено с техпаспортом"})
    req.refresh_from_db()
    building.refresh_from_db()
    assert req.status == HolderRequest.Status.ACCEPTED and req.reviewer == reviewer and req.basis.number == "52-ОД"
    assert building.attrs["wall_material"] == "Кирпич, утеплённый фасад"
    assert building.purpose == "Нежилое здание"
    version = building.versions.get(valid_from=date(2026, 9, 1))
    assert version.author == reviewer and version.basis == req.basis
    assert req.number in version.note and "Ольга Балансодержатель" in version.note
    assert set(version.changed_fields) == {"purpose", "attrs.wall_material"}
    assert PropertyAttachment.objects.filter(object=building, document__in=req.files.all()).count() == 1
    assert Notification.objects.filter(user__username="prop_holder", title__contains="принята").exists()
    with pytest.raises(ph.HolderError, match="уже рассмотрена"):
        ph.accept(req, reviewer)

    login(client, "prop_holder")
    card = client.get(reverse("property-cabinet-object", args=[building.pk]))
    assert req.number in card.content.decode()
    assert client.get(f"{detail}?download={req.files.get().pk}").status_code == 200
    assert client.get(f"{detail}?download=999999").status_code == 404


def test_change_validation(demo):
    holder = User.objects.get(username="prop_holder")
    building = obj(demo, "school")
    with pytest.raises(ph.HolderError, match="Изменений нет"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=building, changes={"purpose": "Нежилое"},
                  effective=date(2026, 10, 1), basis=BASIS)
    with pytest.raises(ph.HolderError, match="не меняет"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=building, changes={"holder_id": 1},
                  effective=date(2026, 10, 1), basis=BASIS)
    with pytest.raises(ph.HolderError, match="раньше даты включения"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=building, changes={"purpose": "x"},
                  effective=date(2000, 1, 1), basis=BASIS)
    with pytest.raises(ph.HolderError, match="номер и дату"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=building, changes={"purpose": "x"},
                  effective=date(2026, 10, 1), basis={"number": ""})
    with pytest.raises(ph.HolderError, match="уже в реестре"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=building,
                  changes={"cadastral_number": obj(demo, "premise").cadastral_number},
                  effective=date(2026, 10, 1), basis=BASIS)


# --- стоимость, новый объект, выбытие, отзыв ----------------------------------

def test_value_new_disposal_and_withdraw(client, demo):
    holder = User.objects.get(username="prop_holder")
    reviewer = User.objects.get(username="prop_enterprises")
    building, bus = obj(demo, "school"), obj(demo, "bus")

    with pytest.raises(ph.HolderError, match="больше балансовой"):
        ph.submit(demo, holder, school(demo), K.VALUE, value_rows=[{"object": building, "kind": "residual", "amount": "99999999"}],
                  effective=date(2026, 1, 1), basis=BASIS)
    with pytest.raises(ph.HolderError, match="балансовую или остаточную"):
        ph.submit(demo, holder, school(demo), K.VALUE, value_rows=[{"object": building, "kind": "cadastral", "amount": "1"}],
                  effective=date(2026, 1, 1), basis=BASIS)
    value = ph.submit(demo, holder, school(demo), K.VALUE,
                      value_rows=[{"object": bus, "kind": "balance", "amount": "4 350 000,00"}],
                      effective=date(2026, 1, 1), basis=BASIS)
    assert value.object == bus and value.changes["values"][0]["old_amount"] is None
    value = ph.accept(value, reviewer)
    stored = bus.values.get(kind=PropertyValue.Kind.BALANCE)
    assert stored.amount == Decimal("4350000.00") and stored.basis == value.basis

    new = ph.submit(demo, holder, school(demo), K.NEW, object_kind="land",
                    changes={"name": "Участок под спортплощадку", "cadastral_number": "23:43:0000001:999", "area": Decimal(800),
                             "attrs.category": "settlements"},
                    effective=date(2026, 10, 15), basis=BASIS)
    assert new.right_kind == PropertyRight.Kind.PERMANENT_USE
    with pytest.raises(ph.HolderError, match="уже в реестре"):
        ph.submit(demo, holder, school(demo), K.NEW, object_kind="land",
                  changes={"name": "Дубль", "cadastral_number": obj(demo, "land").cadastral_number},
                  effective=date(2026, 10, 15), basis=BASIS)
    with pytest.raises(ph.HolderError, match="в будущем"):
        ph.submit(demo, holder, school(demo), K.NEW, object_kind="movable", changes={"name": "Стол"},
                  effective=date(2099, 1, 1), basis=BASIS)
    new = ph.accept(new, reviewer)
    created = new.result_object
    assert created.subsection == "1.1" and created.holder == school(demo) and created.area == Decimal(800)
    assert created.rights.get().kind == PropertyRight.Kind.PERMANENT_USE
    assert created.versions.get().author == reviewer and new.number in created.versions.get().note
    assert created in ph.own_objects(demo, [school(demo).pk])

    disposal = ph.submit(demo, holder, school(demo), K.DISPOSAL, obj=bus, disposal_kind="write_off",
                         effective=date(2026, 11, 1), basis=BASIS)
    ph.accept(disposal, reviewer)
    bus.refresh_from_db()
    assert bus.status == PropertyObject.Status.EXCLUDED and bus.disposal.kind == "write_off"
    with pytest.raises(ph.HolderError, match="исключён"):
        ph.submit(demo, holder, school(demo), K.CHANGE, obj=bus, changes={"name": "x"},
                  effective=date(2026, 11, 2), basis=BASIS)

    pending = ph.submit(demo, holder, school(demo), K.CHANGE, obj=building, changes={"name": "Здание школы № 1"},
                        effective=date(2026, 10, 1), basis=BASIS)
    login(client, "prop_holder")
    client.post(reverse("property-holder-request", args=[pending.pk]), {"action": "withdraw"})
    pending.refresh_from_db()
    assert pending.status == HolderRequest.Status.WITHDRAWN
    with pytest.raises(ph.HolderError):
        ph.accept(pending, reviewer)
    rejected = ph.submit(demo, holder, school(demo), K.CHANGE, obj=building, changes={"name": "Здание школы № 1"},
                         effective=date(2026, 10, 1), basis=BASIS)
    with pytest.raises(ph.HolderError, match="причину"):
        ph.reject(rejected, reviewer, "")
    ph.reject(rejected, reviewer, "Нет техпаспорта")
    assert Notification.objects.filter(user=holder, title__contains="отклонена").exists()
    building.refresh_from_db()
    assert building.name == "Здание школы"


# --- массовая подача стоимости ------------------------------------------------

def _filled(template: bytes, values: dict, extra_rows=()) -> bytes:
    wb = load_workbook(io.BytesIO(template))
    ws = wb.active
    for row in ws.iter_rows(min_row=2):
        key = (row[0].value, row[2].value)
        if key in values:
            row[5].value, row[6].value = values[key]
    for extra in extra_rows:
        ws.append(extra)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_value_xlsx_upload(client, demo):
    login(client, "prop_holder")
    url = reverse("property-cabinet-values")
    template = client.get(url, {"template": "1"})
    assert template.status_code == 200
    rows = list(load_workbook(io.BytesIO(template.content)).active.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 6 and {r[0] for r in rows} == {obj(demo, k).reg_number for k in ("land", "school", "bus")}
    building = obj(demo, "school")
    assert any(r[0] == building.reg_number and r[2] == "Балансовая стоимость" and r[3] == 38450000 for r in rows)

    form = {"effective": "2026-01-01", "basis_kind": "other", "basis_number": "3", "basis_date": "2026-01-20"}
    bad = _filled(template.content, {(building.reg_number, "Балансовая стоимость"): (39000000, None)},
                  [(obj(demo, "premise").reg_number, "", "Балансовая стоимость", None, None, 100, None)])
    resp = client.post(url, {**form, "file": SimpleUploadedFile("s.xlsx", bad)})
    assert resp.status_code == 200 and "не найден среди ваших" in str(resp.context["form"].non_field_errors())
    assert not HolderRequest.objects.filter(kind=K.VALUE, source_file__isnull=False).exists()

    resp = client.post(url, {**form, "file": SimpleUploadedFile("s.txt", b"x")})
    assert "XLSX" in str(resp.context["form"].errors)
    empty = Workbook()
    empty.active.append(["что-то"])
    buf = io.BytesIO()
    empty.save(buf)
    resp = client.post(url, {**form, "file": SimpleUploadedFile("e.xlsx", buf.getvalue())})
    assert "нет столбца" in str(resp.context["form"].non_field_errors())

    good = _filled(template.content, {(building.reg_number, "Балансовая стоимость"): (39000000, None),
                                      (building.reg_number, "Остаточная стоимость"): ("11 500 000,50", 27500000)})
    resp = client.post(url, {**form, "file": SimpleUploadedFile("s.xlsx", good)})
    assert resp.status_code == 302
    req = HolderRequest.objects.get(kind=K.VALUE, source_file__isnull=False)
    assert [(r["kind"], r["amount"]) for r in req.changes["values"]] == [("balance", "39000000"), ("residual", "11500000.5")]
    assert req.changes["values"][0]["old_amount"] == "38450000"
    detail = client.get(resp["Location"])
    assert detail.status_code == 200 and len(detail.context["rows"]) == 2
    assert client.get(f"{resp['Location']}?download={req.source_file_id}").status_code == 200

    ph.accept(req, User.objects.get(username="prop_enterprises"))
    latest = ph.latest_values(building)
    assert latest["balance"].amount == Decimal(39000000) and latest["residual"].depreciation == Decimal(27500000)


# --- экраны, демо-данные, привязка субъекта к организации ---------------------

def test_pages_and_demo(client, demo):
    demo_reqs = HolderRequest.objects.filter(subsystem=demo)
    assert demo_reqs.count() == 3
    assert demo_reqs.get(kind=K.CHANGE).status == HolderRequest.Status.ACCEPTED
    assert obj(demo, "bus").attrs["reg_plate"] == "А123ВС123"

    login(client, "prop_holder")
    create = reverse("property-holder-request-create")
    building = obj(demo, "school")
    pick = client.get(f"{create}?kind=new")
    assert pick.status_code == 200 and pick.context["pick_kind"]
    for url in (f"{create}?kind=new&object_kind=building", f"{create}?kind=value&object={building.pk}",
                f"{create}?kind=disposal&object={building.pk}", f"{create}?kind=change&object={building.pk}",
                reverse("property-holder-requests"), reverse("property-cabinet-values")):
        assert client.get(url).status_code == 200, url
    for r in demo_reqs:
        assert client.get(reverse("property-holder-request", args=[r.pk])).status_code == 200

    resp = _post_form(client, f"{create}?kind=new&object_kind=movable", {
        "name": "Проектор", "included_at": "2026-10-20", "attr_inventory_number": "101340099",
        "right_kind": "operative", "basis_kind": "act", "basis_number": "18", "basis_date": "2026-10-20",
    })
    assert resp.status_code == 302
    created = HolderRequest.objects.get(changes__name="Проектор")
    assert created.object_kind == "movable" and created.changes["attrs.inventory_number"] == "101340099"
    resp = _post_form(client, f"{create}?kind=value&object={building.pk}", {
        "value_kind": "balance", "amount": "39500000", "effective": "2026-07-01",
        "basis_kind": "other", "basis_number": "9", "basis_date": "2026-07-05",
    })
    assert resp.status_code == 302

    login(client, "prop_enterprises")
    assert client.get(reverse("property-cabinet"))["Location"].endswith("?status=submitted")
    listing = client.get(reverse("property-holder-requests"), {"status": "submitted"})
    assert listing.status_code == 200 and len(listing.context["requests"]) == 4
    assert client.get(reverse("property-holder-request-create") + "?kind=new").status_code == 403
    assert client.get(reverse("property-cabinet-object", args=[obj(demo, "premise").pk])).status_code == 200

    login(client, "prop_lease")
    assert client.get(reverse("property-holder-requests")).status_code == 403


def test_subject_organization_link(client, demo):
    login(client, "prop_registry")
    org = Organization.objects.get(subsystem=demo, code="holder-demo")

    def edit(subject, **extra):
        url = reverse("property-subject-edit", args=[subject.pk])
        form = client.get(url).context["form"]
        data = {k: ("" if v is None else v) for k, v in form.initial.items() if k in form.fields and v is not False}
        data.update({"organization": org.pk, "is_active": "on", "effective_date": "2026-10-01", **extra})
        return client.post(url, data)

    tenant = PropertySubject.objects.get(subsystem=demo, inn="2310900003")
    resp = edit(tenant)
    assert resp.status_code == 200 and "только балансодержателю" in str(resp.context["form"].errors)
    assert edit(mup(demo), is_balance_holder="on").status_code == 302
    holder = User.objects.get(username="prop_holder")
    subjects = ph.holder_subjects(holder.subsystem_memberships.get(subsystem=demo))
    assert set(subjects.values_list("inn", flat=True)) == {"2310900001", "2310900002"}
    assert obj(demo, "light") in ph.own_objects(demo, subjects)

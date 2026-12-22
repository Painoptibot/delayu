import csv
import io
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from delayu.models import (
    Claim,
    LeaseContract,
    Notification,
    ObligationTerms,
    PaymentRefund,
    PrintTemplate,
    PrintTemplateRevision,
    PropertyQuery,
    PropertyReportRun,
    PropertyReportSubscription,
    Subsystem,
)
from delayu.services import property_claims, property_formula
from delayu.services import property_query as pq
from delayu.services import property_report_schedule as sched
from delayu.services import property_reports as pr
from delayu.services import property_template_admin as ta
from delayu.services import property_templates as pt
from delayu.services.docx_render import _paragraph_text
from delayu.services.property_accrual import formula_of, terms_on
from delayu.services.property_payment_forms import amount_words
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
Sub = PropertyReportSubscription


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def no_2fa(monkeypatch):
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda *a, **k: False)


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def docx_text(content: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(content))
    return "\n".join(_paragraph_text(p) for p in doc.element.body.iter(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"))


def _rent_change(demo, day=date(2026, 11, 1)):
    contract = LeaseContract.objects.get(subsystem=demo, legacy_id="demo-lease")
    ob = contract.obligations.get()
    params = terms_on(ob, day)
    names = property_formula.names(formula_of(ob))
    key = next(k for k, v in params.items() if k in names and Decimal(str(v)) > 0)
    ObligationTerms.objects.create(obligation=ob, valid_from=day, params={**params, key: str(Decimal(str(params[key])) * Decimal("1.1"))},
                                   note="Индексация ×1,1")
    return contract


# --- Формы каталога -----------------------------------------------------------------------------

def test_every_catalog_report_builds_and_exports(demo):
    """Приёмка этапа 8: каждая форма каталога формируется на демо-данных во всех форматах."""
    for form_title, forms_ in pr.CATALOG:
        for form in forms_:
            if not form.report:
                continue
            report = pr.REPORTS[form.report]
            values, _, errors = pr.parse_params(report, dict(form.preset))
            assert not errors, (form_title, form.title, errors)
            table = report.build(demo, values)
            assert table.columns and table.title
            for row in table.rows:
                assert len(row) == len(table.columns), form.title
            xlsx, _ = pr.export(table, "xlsx")
            wb = load_workbook(io.BytesIO(xlsx))
            assert wb.active.max_row >= 2 + len(table.rows)
            text = pr.export(table, "csv")[0].decode("utf-8-sig")
            assert len(list(csv.reader(io.StringIO(text), delimiter=";"))) >= 1 + len(table.rows)
            ods = zipfile.ZipFile(io.BytesIO(pr.export(table, "ods")[0]))
            assert ods.namelist()[0] == "mimetype"
            assert ods.read("mimetype") == b"application/vnd.oasis.opendocument.spreadsheet"
            assert b"table:table-row" in ods.read("content.xml")


def test_registry_and_treasury_on_date(demo):
    today = timezone.localdate()
    reg = pr.build(demo, "registry", {"subsection": "", "on_date": today})
    assert len(reg.rows) >= 5
    before = pr.build(demo, "registry", {"subsection": "", "on_date": date(2000, 1, 1)})
    assert before.rows == []
    land = pr.build(demo, "registry", {"subsection": "1.1", "on_date": today})
    assert all(r[2] == "Земельный участок" for r in land.rows)
    value = pr.build(demo, "treasury_value", {"on_date": today})
    total_objects = value.totals[1]
    treasury = sum(len(pr.build(demo, "treasury", {"scope": s, "on_date": today}).rows) for s in ("land", "realty", "movable"))
    assert treasury == total_objects
    summary = pr.build(demo, "objects_summary", {"on_date": today})
    assert summary.totals[1] == len(reg.rows)


def test_finance_reports_match_settlement(demo):
    from delayu.services import property_settlement as st

    today = timezone.localdate()
    debts = pr.build(demo, "debts", {"group": "", "on_date": today})
    data = st.debt_report(demo, today)
    assert debts.totals[7] == sum((r["debt"] for r in data["rows"]), Decimal(0))
    receivables = pr.build(demo, "receivables", {"on_date": today})
    assert receivables.totals[2] == data["receivable"]
    contracts = pr.build(demo, "contracts", {"group": "", "on_date": today})
    assert {r[1] for r in contracts.rows} == set(pr.contracts_on(demo, today).values_list("number", flat=True))
    assert any(r[9] for r in contracts.rows), "годовой размер платы рассчитан"
    gaps = pr.build(demo, "gisgmp_gaps", {"on_date": today})
    for row in gaps.rows:
        assert row[5]


def test_rent_notices_zip(demo):
    contract = _rent_change(demo)
    params = {"start": date(2026, 11, 1), "end": date(2026, 11, 30)}
    table = pr.build(demo, "rent_notices", params)
    assert [r[1] for r in table.rows] == [contract.number]
    assert table.rows[0][6] > table.rows[0][5]
    archive = zipfile.ZipFile(io.BytesIO(pr.rent_notices_zip(demo, params)))
    assert len(archive.namelist()) == 1
    text = docx_text(archive.read(archive.namelist()[0]))
    assert contract.number in text and "01.11.2026" in text and "Индексация" in text


def test_report_pages_and_rights(demo, client):
    login(client, "prop_finance")
    resp = client.get(reverse("property-reports"))
    assert resp.status_code == 200
    html = resp.content.decode()
    assert "Реестр земельных участков" in html and "ожидает образец" in html
    url = reverse("property-report", args=["debts"])
    resp = client.get(url, {"group": "property", "on_date": "2026-11-01", "run": "1"})
    assert resp.status_code == 200 and resp.context["table"] is not None
    resp = client.get(url, {"on_date": "2026-11-01", "export": "xlsx"})
    assert resp["Content-Type"].startswith("application/vnd.openxmlformats")
    resp = client.get(url, {"on_date": "bad", "run": "1"})
    assert resp.status_code == 200 and resp.context["errors"]
    assert client.get(reverse("property-report", args=["nope"])).status_code == 404

    login(client, "prop_registry")  # P09 есть, P05 нет
    assert client.get(reverse("property-report", args=["registry"]), {"run": "1"}).status_code == 200
    assert client.get(url, {"run": "1"}).status_code == 403
    catalog = client.get(reverse("property-reports")).content.decode()
    assert "нет прав" in catalog

    login(client, "prop_legal")  # P09 нет
    assert client.get(reverse("property-reports")).status_code == 403


# --- Конструктор выборок -----------------------------------------------------------------------

def test_query_builder_filters_and_grouping(demo):
    table = pq.run(demo, "contracts", {"fields": ["number", "kind", "tenant__name"],
                                       "filters": [{"field": "status", "op": "eq", "value": "active"}]})
    assert len(table.rows) == LeaseContract.objects.filter(subsystem=demo, status="active").count()
    grouped = pq.run(demo, "accruals", {"group": "contract__number", "sums": ["amount"]})
    assert grouped.totals[1] == sum(r[1] for r in grouped.rows)
    from delayu.models import PropertyAccrual

    assert grouped.totals[2] == sum(PropertyAccrual.objects.filter(contract__subsystem=demo).values_list("amount", flat=True))
    with pytest.raises(pr.ReportError):
        pq.run(demo, "payments", {"filters": [{"field": "amount", "op": "gte", "value": "много"}]})
    with pytest.raises(pr.ReportError):
        pq.run(demo, "payments", {"group": "password"})
    # Поле вне белого списка игнорируется, а не попадает в запрос.
    table = pq.run(demo, "subjects", {"fields": ["name", "organization__users__password"]})
    assert [c.label for c in table.columns] == ["Наименование / ФИО"]
    from delayu.models import PropertyObject

    empty = pq.run(demo, "objects", {"fields": ["reg_number"],
                                     "filters": [{"field": "cadastral_number", "op": "empty", "value": ""}]})
    assert len(empty.rows) == PropertyObject.objects.filter(subsystem=demo, cadastral_number="").count() > 0


def test_query_builder_pages_save_share(demo, client):
    finance = login(client, "prop_finance")
    url = reverse("property-report-query")
    resp = client.get(url, {"entity": "payments", "fields": ["date", "amount", "payer_name"], "ff0": "status", "fo0": "eq",
                            "fv0": "unallocated", "run": "1"})
    assert resp.status_code == 200 and resp.context["table"] is not None
    resp = client.get(url, {"entity": "payments", "export": "ods"})
    assert resp["Content-Type"] == "application/vnd.oasis.opendocument.spreadsheet"
    resp = client.post(url, {"entity": "payments", "fields": ["date", "amount"], "group": "status", "sums": ["amount"],
                             "name": "Платежи по статусам", "shared": "1"})
    saved = PropertyQuery.objects.get(name="Платежи по статусам")
    assert saved.owner == finance and saved.shared and saved.spec["group"] == "status"
    resp = client.get(url, {"q": saved.pk})
    assert resp.status_code == 302 and "group=status" in resp["Location"]

    login(client, "prop_lease")  # тот же отдел — общая выборка видна
    assert client.get(url, {"q": saved.pk}).status_code == 302
    resp = client.post(url, {"action": "delete", "pk": saved.pk})
    assert resp.status_code == 403 and PropertyQuery.objects.filter(pk=saved.pk).exists()
    saved.shared = False
    saved.save()
    assert client.get(url, {"q": saved.pk}).status_code == 404

    login(client, "prop_registry")  # нет прав на P05 — сущность «Платежи» недоступна
    assert client.get(url, {"entity": "payments", "run": "1"}).status_code == 403


# --- Регламентные отчёты -----------------------------------------------------------------------

def test_next_run_schedule(demo):
    tz = timezone.get_current_timezone()
    sub = Sub(frequency="daily", run_hour=7)
    assert sched.next_run(sub, datetime(2026, 11, 12, 6, 0, tzinfo=tz)) == datetime(2026, 11, 12, 7, 0, tzinfo=tz)
    assert sched.next_run(sub, datetime(2026, 11, 12, 8, 0, tzinfo=tz)) == datetime(2026, 11, 13, 7, 0, tzinfo=tz)
    sub = Sub(frequency="weekly", weekday=1, run_hour=9)  # 12.11.2026 — четверг
    assert sched.next_run(sub, datetime(2026, 11, 12, 10, 0, tzinfo=tz)) == datetime(2026, 11, 16, 9, 0, tzinfo=tz)
    sub = Sub(frequency="monthly", month_day=31, run_hour=7)
    assert sched.next_run(sub, datetime(2026, 11, 12, 10, 0, tzinfo=tz)) == datetime(2026, 11, 30, 7, 0, tzinfo=tz)
    sub = Sub(frequency="monthly", month_day=1, run_hour=7)
    assert sched.next_run(sub, datetime(2026, 12, 2, 10, 0, tzinfo=tz)) == datetime(2027, 1, 1, 7, 0, tzinfo=tz)


def test_subscription_run_delivers_file(demo, client):
    sub = Sub.objects.get(subsystem=demo, report_code="debts")
    finance = User.objects.get(username="prop_finance")
    sub.emails = "buh@example.org"
    sub.next_run_at = timezone.now() - timedelta(minutes=1)
    sub.save()
    call_command("property_reports_run", verbosity=0)
    run = PropertyReportRun.objects.get(subscription=sub)
    assert run.status == "ok" and run.document is not None
    assert run.delivery["notified"] == 1 and run.delivery["emails"] == ["buh@example.org", finance.email]
    assert "не отправлено" in run.delivery["mail"]  # почтовый транспорт в тестах не настроен
    note = Notification.objects.get(user=finance, link=f"/property/reports/runs/{run.pk}/")
    assert "сформирован" in note.title
    sub.refresh_from_db()
    assert sub.next_run_at > timezone.now()

    login(client, "prop_finance")
    resp = client.get(reverse("property-report-run", args=[run.pk]))
    assert resp.status_code == 200
    load_workbook(io.BytesIO(b"".join(resp.streaming_content)))
    login(client, "prop_lease")  # не получатель и не автор
    assert client.get(reverse("property-report-run", args=[run.pk])).status_code == 403


def test_subscription_errors_and_rights(demo):
    query = PropertyQuery.objects.get(subsystem=demo)
    registry_user = User.objects.get(username="prop_registry")
    sub = Sub.objects.create(subsystem=demo, name="Чужая выборка", query=query, owner=registry_user, fmt="csv")
    sub.recipients.add(registry_user)
    run = sched.run_subscription(sub)
    assert run.status == "ok"  # договоры: P03 на просмотр есть
    sub2 = Sub.objects.create(subsystem=demo, name="Долги без прав", report_code="debts", owner=registry_user)
    run = sched.run_subscription(sub2)
    assert run.status == "error" and "нет прав" in run.message
    assert Notification.objects.filter(user=registry_user, title__contains="не сформирован").exists()


def test_subscription_form(demo, client):
    login(client, "prop_finance")
    url = reverse("property-report-subscription-create")
    resp = client.get(url, {"report": "osv", "group": "land"})
    assert resp.status_code == 200
    form = resp.context["form"]
    assert form.fields["p_group"].initial == "land"
    finance = User.objects.get(username="prop_finance")
    resp = client.post(f"{url}?report=osv", {
        "name": "ОСВ по земле", "fmt": "ods", "frequency": "weekly", "run_hour": "8", "weekday": "", "month_day": "",
        "recipients": [finance.pk], "emails": "bad-address", "is_active": "on",
        "p_group": "land", "p_start": "year_start", "p_end": "prev_month_end",
    })
    assert resp.status_code == 200
    errors = resp.context["form"].errors
    assert "weekday" in errors and "emails" in errors
    resp = client.post(f"{url}?report=osv", {
        "name": "ОСВ по земле", "fmt": "ods", "frequency": "weekly", "run_hour": "8", "weekday": "5", "month_day": "",
        "recipients": [finance.pk], "emails": "", "is_active": "on",
        "p_group": "land", "p_start": "year_start", "p_end": "prev_month_end",
    })
    assert resp.status_code == 302
    sub = Sub.objects.get(name="ОСВ по земле")
    assert sub.params == {"group": "land", "start": "year_start", "end": "prev_month_end"}
    assert timezone.localtime(sub.next_run_at).isoweekday() == 5
    resp = client.post(reverse("property-report-subscriptions"), {"pk": sub.pk, "action": "run"})
    assert resp.status_code == 302 and sub.runs.get().status == "ok"

    login(client, "prop_uzhv")  # P09 только просмотр
    assert client.get(url, {"report": "registry"}).status_code == 403


# --- Шаблоны P12 -----------------------------------------------------------------------------

def _edited(code: str, old: str, new: str) -> bytes:
    from docx import Document

    doc = Document(io.BytesIO(pt.BUILTIN[code][1]()))
    for p in doc.paragraphs:
        for run in p.runs:
            if old in run.text:
                run.text = run.text.replace(old, new)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_template_upload_used_immediately_and_rollback(demo, client, no_2fa):
    admin = login(client, "prop_admin")
    claim = Claim.objects.filter(subsystem=demo).first()
    assert "ПРЕТЕНЗИЯ" in docx_text(property_claims.claim_docx(claim))

    url = reverse("property-print-template", args=["property_claim"])
    assert client.get(url).status_code == 200
    content = _edited("property_claim", "ПРЕТЕНЗИЯ", "ТРЕБОВАНИЕ ОБ ОПЛАТЕ {{ debtor_rating }}")
    resp = client.post(url, {"action": "upload", "note": "форма ДМСиГЗ",
                             "file": SimpleUploadedFile("claim.docx", content)}, follow=True)
    msgs = [str(m) for m in resp.context["messages"]]
    assert any("уже используется" in m for m in msgs), msgs
    assert any("debtor_rating" in m for m in msgs), "неизвестная метка — предупреждение"
    text = docx_text(property_claims.claim_docx(claim))
    assert "ТРЕБОВАНИЕ ОБ ОПЛАТЕ" in text and "ПРЕТЕНЗИЯ" not in text
    tpl = PrintTemplate.objects.get(subsystem=demo, code="property_claim")
    rev = PrintTemplateRevision.objects.get(template=tpl)
    assert rev.author == admin and ta.is_customized(demo, "property_claim")

    client.post(url, {"action": "restore", "revision": rev.pk})
    assert "ПРЕТЕНЗИЯ" in docx_text(property_claims.claim_docx(claim))
    assert tpl.property_revisions.count() == 2

    client.post(url, {"action": "upload", "file": SimpleUploadedFile("c.docx", content)})
    client.post(url, {"action": "reset"})
    assert not ta.is_customized(demo, "property_claim")
    assert "ПРЕТЕНЗИЯ" in docx_text(property_claims.claim_docx(claim))


def test_template_validation_rejects_broken(demo, client, no_2fa):
    login(client, "prop_admin")
    url = reverse("property-print-template", args=["property_extract"])
    resp = client.post(url, {"action": "upload", "file": SimpleUploadedFile("x.docx", b"not a docx")}, follow=True)
    assert any("не является документом Word" in str(m) for m in resp.context["messages"])
    from docx import Document

    doc = Document(io.BytesIO(pt.BUILTIN["property_extract"][1]()))
    doc.add_paragraph("{% if purpose %}")
    buf = io.BytesIO()
    doc.save(buf)
    resp = client.post(url, {"action": "upload", "file": SimpleUploadedFile("x.docx", buf.getvalue())}, follow=True)
    assert any("Ошибка в шаблоне" in str(m) for m in resp.context["messages"])
    assert not PrintTemplateRevision.objects.filter(template__code="property_extract").exists()
    assert not ta.is_customized(demo, "property_extract")


def test_template_pages_samples_and_rights(demo, client, no_2fa):
    login(client, "prop_admin")
    resp = client.get(reverse("property-print-templates"))
    assert resp.status_code == 200 and len(resp.context["rows"]) == len(pt.BUILTIN)
    for code in pt.BUILTIN:
        page = client.get(reverse("property-print-template", args=[code]))
        assert page.status_code == 200 and page.context["has_sample"], code
        assert not page.context["unknown"], (code, page.context["unknown"])
        sample = client.get(reverse("property-print-template", args=[code]), {"download": "sample"})
        assert sample["Content-Type"].startswith("application/vnd.openxmlformats-officedocument.wordprocessingml")
    assert client.get(reverse("property-print-template", args=["nope"])).status_code == 404
    login(client, "prop_finance")
    assert client.get(reverse("property-print-templates")).status_code == 403


# --- Платёжные формы ---------------------------------------------------------------------------

def test_payment_forms(demo, client):
    assert amount_words(Decimal("1500.00")) == "Одна тысяча пятьсот рублей 00 копеек"
    assert amount_words(Decimal("2021.51")) == "Две тысячи двадцать один рубль 51 копейка"
    assert amount_words(Decimal("0.05")) == "Ноль рублей 05 копеек"
    assert amount_words(Decimal(1000000)) == "Один миллион рублей 00 копеек"
    refund = PaymentRefund.objects.get(payment__subsystem=demo, payment__doc_number="905")
    login(client, "prop_finance")
    resp = client.get(reverse("property-refund-form", args=[refund.pk, "order"]))
    text = docx_text(resp.content)
    assert "ПЛАТЁЖНОЕ ПОРУЧЕНИЕ" in text and "Одна тысяча пятьсот рублей" in text and "03100643000000011800" in text
    text = docx_text(client.get(reverse("property-refund-form", args=[refund.pk, "refund"])).content)
    assert "ЗАЯВКА НА ВОЗВРАТ" in text and "Сидорова" in text
    text = docx_text(client.get(reverse("property-payment-form", args=[refund.payment_id, "query"])).content)
    assert "о выявлении принадлежности платежа" in text and "905" in text
    assert client.get(reverse("property-payment-form", args=[refund.payment_id, "x"])).status_code == 404
    login(client, "prop_registry")
    assert client.get(reverse("property-refund-form", args=[refund.pk, "order"])).status_code == 403

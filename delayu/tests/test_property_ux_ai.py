import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.template import Context, Template
from django.urls import reverse
from django.utils import timezone

from delayu.models import (
    AiRequestLog,
    Claim,
    ClaimBatch,
    ControlEvent,
    Lawsuit,
    LeaseContract,
    Notification,
    PropertyAppeal,
    PropertyObject,
    PropertySubject,
    Subsystem,
)
from delayu.models_property import PropertyObjectPoint
from delayu.models_property_payments import Payment
from delayu.services import property_ai as ai
from delayu.services import property_analytics as pa
from delayu.services import property_control as ctl
from delayu.services import property_deadlines as pd
from delayu.services import property_quality as dq
from delayu.services import property_reports as pr
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def demo(db, settings, tmp_path, monkeypatch):
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda *a, **k: False)
    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.DELAYU_LLM_API_KEY = ""
    settings.OPENAI_API_KEY = ""
    settings.DELAYU_LLM_BASE_URL = "https://api.openai.com/v1"
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def obj(demo, key):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=f"demo-{key}")


def login(client, username="prop_admin"):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def run(code, demo, data=None):
    report = pr.REPORTS[code]
    values, _, errors = pr.parse_params(report, data or {})
    assert not errors
    return report.build(demo, values)


# --- сроки, рабочий стол, бейджи ---------------------------------------------------------------

def test_deadlines_collect_and_notify(demo):
    items = pd.collect(demo)
    assert items and items == sorted(items, key=lambda i: (i.due, i.module))
    assert {i.level for i in items} <= {pd.OVERDUE, pd.SOON, pd.ON_TIME}
    assert sum(pd.counts(items).values()) == len(items)
    first = pd.notify(demo)
    assert first["sent"] > 0
    assert pd.notify(demo)["sent"] == 0
    assert Notification.objects.filter(subsystem=demo, level=Notification.Level.URGENT).exists()


def test_deadline_badge_tag():
    today = timezone.localdate()
    tpl = Template('{% load property_ui %}{% deadline_badge due status "open in_work" %}')
    assert "danger" in tpl.render(Context({"due": today - timedelta(days=2), "status": "open"}))
    assert "warning" in tpl.render(Context({"due": today + timedelta(days=1), "status": "open"}))
    assert "success" in tpl.render(Context({"due": today + timedelta(days=20), "status": "in_work"}))
    closed = tpl.render(Context({"due": today - timedelta(days=2), "status": "answered"}))
    assert "danger" not in closed and "text-muted" in closed


def test_hub(client, demo):
    login(client)
    resp = client.get(reverse("property-hub"))
    assert resp.status_code == 200
    ctx = resp.context
    assert ctx["deadlines"] and ctx["deadline_counts"]
    assert len(ctx["finance"]["labels"]) == 12 and ctx["finance"]["penalty"] >= 0
    assert ctx["analytics"]["vacant"] >= 1 and ctx["analytics"]["egrn"]["total"] >= 1
    assert client.get(reverse("property-hub"), {"mine": "1"}).status_code == 200


def test_object_card_badges_and_timeline(client, demo):
    login(client)
    for key in ("land", "premise"):
        resp = client.get(reverse("property-object-detail", args=[obj(demo, key).pk]))
        assert resp.status_code == 200 and resp.context["card_timeline"]
    assert all(b["label"] for b in resp.context["card_badges"]) and resp.context["card_badges"]


# --- карта и фотофиксация --------------------------------------------------------------------

def test_map_points_and_save(client, demo):
    login(client, "prop_registry")
    url = reverse("property-map")
    data = client.get(url, {"format": "json"}).json()
    assert data["points"] and set(data["counts"]) >= {"lease", "treasury"}
    premise = obj(demo, "premise")
    resp = client.post(url, json.dumps({"id": premise.pk, "lat": 45.04, "lng": 38.98, "source": "manual"}),
                       content_type="application/json")
    assert resp.status_code == 200
    point = PropertyObjectPoint.objects.get(object=premise)
    assert point.source == "manual"
    bad = client.post(url, json.dumps({"id": premise.pk, "lat": 55.75, "lng": 37.6}), content_type="application/json")
    assert bad.status_code == 400
    assert client.get(url).status_code == 200


def test_control_photo(client, demo):
    today = timezone.localdate()
    event = ctl.create_event(demo, scope=ControlEvent.Scope.PROPERTY, kind=ControlEvent.Kind.USE_CHECK,
                             object=obj(demo, "premise"), date_from=today, date_to=today)
    photo_file = SimpleUploadedFile("p.jpg", b"\xff\xd8\xff\xe0jpeg", content_type="image/jpeg")
    with pytest.raises(ctl.ControlError, match="при проведении"):
        ctl.add_photo(event, upload=photo_file)
    ctl.start(event, day=today)
    photo = ctl.add_photo(event, upload=SimpleUploadedFile("p.jpg", b"\xff\xd8\xff\xe0jpeg", content_type="image/jpeg"),
                          lat="45.03", lng="38.97", accuracy="20")
    assert photo.lat and photo.document
    assert PropertyObjectPoint.objects.get(object=event.object).source == "inspection"
    with pytest.raises(ctl.ControlError, match="JPEG"):
        ctl.add_photo(event, upload=SimpleUploadedFile("a.txt", b"x", content_type="text/plain"))
    login(client, "prop_land")
    url = reverse("property-control-detail", args=[event.pk])
    assert client.get(url).status_code == 200
    assert client.get(url, {"photo": photo.pk}).status_code == 200


# --- аналитика ---------------------------------------------------------------------------------

def test_egrn_check_and_yield(demo):
    rows = pa.egrn_state(demo)
    summary = pa.egrn_summary(rows)
    assert summary["total"] == len(rows) and summary["missing"] >= 1
    table = run("egrn_check", demo, {"scope": "all"})
    assert len(table.rows) == summary["total"] and table.notes
    income = pa.yield_analysis(demo)
    assert income["vacant"] and income["vacant_lost"] > 0
    assert all(r.object.in_treasury for r in income["vacant"])
    assert run("vacant", demo).totals[-1] == income["vacant_lost"]
    assert run("below_market", demo).notes


def test_scheduled_commands(demo):
    from io import StringIO

    from delayu.models import PropertyExchange

    before = PropertyExchange.objects.filter(subsystem=demo, service=PropertyExchange.Service.EGRN).count()
    out = StringIO()
    call_command("property_egrn_reconcile", limit=2, stdout=out)
    sent = PropertyExchange.objects.filter(subsystem=demo, service=PropertyExchange.Service.EGRN).count() - before
    assert 1 <= sent <= 2 and "запрошено" in out.getvalue()
    call_command("property_weekly_summary", no_send=True, stdout=out)
    call_command("property_deadlines", stdout=out)
    assert "сроков к контролю" in out.getvalue()
    assert Notification.objects.filter(subsystem=demo, level=Notification.Level.URGENT).exists()


def test_data_quality(demo):
    PropertySubject.objects.create(subsystem=demo, name="ООО «Дубль»", inn="2310000001")
    PropertySubject.objects.create(subsystem=demo, name="ООО «Дубль-2»", inn="2310000001")
    issues = dq.check(demo)
    codes = {i.check for i in issues}
    assert {"subject_inn", "subject_dup_inn"} <= codes
    table = run("data_quality", demo, {"check": "subject_dup_inn"})
    assert len(table.rows) == 2


def test_debtors_preset_and_mass_claims_all(client, demo):
    login(client, "prop_legal")
    url = reverse("property-debtors")
    assert client.get(url, {"min_days": "60"}).status_code == 200
    before = ClaimBatch.objects.count()
    resp = client.post(url, {"action": "claims", "scope": "all", "due_days": "30", "delivery": "post"})
    assert resp.status_code == 302
    assert ClaimBatch.objects.count() == before + 1


# --- ИИ: автономный режим --------------------------------------------------------------------

def test_mask_roundtrip():
    text = "ИНН 2310031475\n- тел. +7 918 123-45-67, сумма 29 380 000,00 руб., почта a@b.ru"
    masked, mapping = ai.mask(text)
    assert "2310031475" not in masked and "a@b.ru" not in masked and "[#1]\n- " in masked
    assert ai.unmask(masked, mapping) == text


def test_status_offline(demo):
    assert ai.status(demo)["online"] is False
    with pytest.raises(ai.AiUnavailable):
        ai.ask(demo, None, "P01", "t", "s", "p")


def test_payment_candidates_offline(demo):
    contract = LeaseContract.objects.filter(subsystem=demo, status="active").exclude(tenant__inn="").first()
    payment = Payment.objects.create(subsystem=demo, date=timezone.localdate(), amount=Decimal("123.45"),
                                     payer_name=contract.tenant.name, payer_inn=contract.tenant.inn,
                                     purpose=f"Оплата по договору № {contract.number}", fingerprint="t1")
    cands = ai.payment_candidates(payment)
    assert cands[0]["contract"] == contract and cands[0]["score"] >= 90
    pick = ai.payment_ai_pick(payment, cands, None)
    assert pick["choice"]["contract"] == contract and pick["reason"].startswith("Правила")
    stranger = Payment.objects.create(subsystem=demo, date=timezone.localdate(), amount=Decimal(1), payer_name="Некто",
                                      purpose="без назначения", fingerprint="t2")
    assert ai.payment_candidates(stranger) == []
    assert ai.payment_ai_pick(stranger, [], None)["choice"] is None


def test_payment_ai_pick_reason_uses_rule_facts(demo, monkeypatch):
    contract = LeaseContract.objects.filter(subsystem=demo, status="active").exclude(tenant__inn="").first()
    payment = Payment.objects.create(subsystem=demo, date=timezone.localdate(), amount=Decimal("123.45"),
                                     payer_name=contract.tenant.name, payer_inn=contract.tenant.inn,
                                     purpose="Аренда", fingerprint="t4")
    cands = ai.payment_candidates(payment)
    monkeypatch.setattr(ai, "ask", lambda *a, **k: ('{"choice": 1, "reason": "совпадает назначение"}', "test-model"))
    pick = ai.payment_ai_pick(payment, cands, None)
    assert pick["choice"]["contract"] == contract and pick["model"] == "test-model"
    assert "ИНН плательщика совпадает" in pick["reason"] and "Пояснение модели: совпадает назначение" in pick["reason"]
    monkeypatch.setattr(ai, "ask", lambda *a, **k: ('{"choice": 1, "reason": "ИНН плательщика совпадает"}', "m"))
    assert "Пояснение модели" not in ai.payment_ai_pick(payment, cands, None)["reason"]
    monkeypatch.setattr(ai, "ask", lambda *a, **k: ('{"choice": 9}', "test-model"))
    assert ai.payment_ai_pick(payment, cands, None)["choice"] is None


def test_parse_appeal_offline(demo):
    land = obj(demo, "land")
    text = (f"От ООО «Ромашка», ИНН 2310031475, тел. +7 918 123-45-67. Прошу предоставить в аренду земельный участок "
            f"с кадастровым номером {land.cadastral_number}.")
    data = ai.parse_appeal(demo, None, text)
    assert data["applicant_name"] == "ООО «Ромашка»" and data["inn"] == "2310031475"
    assert data["cadastral_number"] == land.cadastral_number and data["object"] == land.reg_number
    assert data["kind"] in ("land", "lease") and data["offline"] and "+7 918" in data["applicant_contact"]


def test_ask_registry_rules(demo):
    spec, model, _ = ai.question_spec(demo, None, "пустующие помещения казны площадью больше 50 кв. м")
    assert spec == {"entity": "objects", "object_kind": "premise", "in_treasury": True, "vacant": True,
                    "area_min": Decimal(50)} and model == ""
    result = ai.run_spec(demo, spec)
    assert result["total"] == len(result["rows"]) >= 1
    assert ai.run_spec(demo, ai.question_rules("должники с долгом больше 100"))["summary"].startswith("Должников")
    assert ai.run_spec(demo, ai.question_rules("просроченные обращения"))["total"] >= 1
    assert ai.describe_spec(spec)[0] == "Объекты реестра"


def test_drafts_and_summary_offline(demo):
    claim = Claim.objects.filter(subsystem=demo).first()
    suit = Lawsuit.objects.filter(subsystem=demo).first()
    appeal = PropertyAppeal.objects.filter(subsystem=demo).first()
    for kind, item in (("claim", claim), ("lawsuit", suit), ("appeal", appeal)):
        draft = ai.build_draft(kind, item, generate=True)
        assert draft.offline and draft.text and draft.facts
    assert ai.draft_docx("t", "строка").startswith(b"PK")
    summary = ai.weekly_summary(demo)
    assert summary["offline"] and "Обращения:" in summary["text"]
    assert ai.send_weekly_summary(demo, summary) >= 1


def test_egrn_text_compare(demo):
    land = obj(demo, "land")
    text = (f"Кадастровый номер: {land.cadastral_number}\nПлощадь, м2: 9999,9\n"
            "Кадастровая стоимость, руб.: 1 234 567,89\nСобственность, № 23:43:0000001:101-23/001/2020-1 от 01.02.2020")
    data = ai.parse_egrn_text(text)
    assert data["area"] == "9999.90" and data["cadastral_value"] == "1234567.89" and data["rights"][0]["date"] == "2020-02-01"
    result = ai.egrn_pdf_check(land, SimpleUploadedFile("v.txt", text.encode()), None)
    assert result["recognized"] and any(d["code"] == "area" for d in result["diff"])


# --- ИИ: модель через шлюз -------------------------------------------------------------------

def test_ask_through_gateway_masks_and_logs(demo, settings, monkeypatch):
    settings.DELAYU_LLM_BASE_URL = "http://127.0.0.1:9/v1"
    settings.DELAYU_LLM_API_KEY = "x"
    settings.DELAYU_LLM_MODEL = "m-small"
    settings.DELAYU_LLM_MODEL_DEMO = "m-big"
    seen = {}

    def handler(request):
        body = json.loads(request.content)
        seen["model"], seen["prompt"] = body["model"], body["messages"][1]["content"]
        if body["model"] == "m-big":
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"choice": 1, "reason": "ИНН [#1]"}'}}]})

    real = httpx.Client
    monkeypatch.setattr(ai.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    assert ai.status(demo)["online"]
    text, model = ai.ask(demo, None, "P05", "test", "sys", "ИНН 2310031475", json_mode=True)
    assert model == "m-small" and "2310031475" not in seen["prompt"]
    assert ai.parse_json(text) == {"choice": 1, "reason": "ИНН 2310031475"}
    log = AiRequestLog.objects.filter(subsystem=demo, module_code="P05").latest("pk")
    assert "2310031475" not in log.prompt and log.meta["task"] == "test"


# --- экраны ИИ ----------------------------------------------------------------------------------

def test_ai_views(client, demo):
    user = login(client)
    resp = client.get(reverse("property-ai-ask"), {"q": "земельные участки"})
    assert resp.status_code == 200 and resp.context["result"]["total"] >= 1

    url = reverse("property-ai-summary")
    assert client.get(url).context["summary"] is None
    client.post(url, {"action": "generate"})
    assert client.get(url).context["summary"]["facts"]
    client.post(url, {"action": "send"})
    assert Notification.objects.filter(user=user, link=url).exists()

    resp = client.post(reverse("property-appeal-parse"), {"text": "ООО «Ромашка», ИНН 2310031475. Прошу выдать выписку из реестра."})
    assert resp.status_code == 200 and "kind=extract" in resp.context["create_url"]
    form = client.get(resp.context["create_url"]).context["form"]
    assert form.initial["kind"] == "extract"

    claim = Claim.objects.filter(subsystem=demo).first()
    draft_url = reverse("property-ai-draft", args=["claim", claim.pk])
    assert client.get(draft_url).status_code == 200
    resp = client.post(draft_url, {"action": "generate"})
    assert resp.context["draft"].text
    assert client.post(draft_url, {"action": "docx", "text": "Текст"})["Content-Type"].endswith("document")
    assert client.get(reverse("property-ai-draft", args=["nope", claim.pk])).status_code == 404

    land = obj(demo, "land")
    resp = client.post(reverse("property-object-egrn-pdf", args=[land.pk]),
                       {"file": SimpleUploadedFile("v.txt", f"Кадастровый номер: {land.cadastral_number}".encode())})
    assert resp.status_code == 200 and resp.context["result"]["recognized"]

    for code in ("egrn_check", "vacant", "below_market", "data_quality"):
        assert client.get(reverse("property-report", args=[code])).status_code == 200


def test_payment_detail_candidates(client, demo):
    login(client, "prop_finance")
    contract = LeaseContract.objects.filter(subsystem=demo, status="active").exclude(tenant__inn="").first()
    payment = Payment.objects.create(subsystem=demo, date=timezone.localdate(), amount=Decimal("10.00"),
                                     payer_name=contract.tenant.name, payer_inn="", fingerprint="t3",
                                     purpose=f"аренда по дог. {contract.number}")
    url = reverse("property-payment-detail", args=[payment.pk])
    resp = client.get(url)
    assert resp.status_code == 200
    assert [c["contract"] for c in resp.context["candidates"]][:1] == [contract]
    assert client.post(url, {"action": "ai_pick"}).status_code == 302
    pick = client.get(url).context["ai_pick"]
    assert pick["reason"] and pick["contract"] in (None, contract.pk)

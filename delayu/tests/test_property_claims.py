from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import Correspondence, Subsystem
from delayu.models_property_claims import (
    Claim,
    ClaimBatch,
    Enforcement,
    Lawsuit,
    Restructuring,
)
from delayu.models_property_contracts import (
    FinancialObligation,
    LeaseContract,
    PropertyAccrual,
)
from delayu.services import property_claims as pc
from delayu.services import property_payments as pay
from delayu.services.property_debt import contract_balance
from delayu.services.property_penalty import compute
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
D = Decimal


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def lawyer(demo):
    return User.objects.get(username="prop_legal")


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def servitude(demo):
    return LeaseContract.objects.get(subsystem=demo, legacy_id="demo-servitude")


def lease(demo):
    return LeaseContract.objects.get(subsystem=demo, legacy_id="demo-lease")


@pytest.mark.parametrize(("price", "court", "procedure", "expected"), [
    ("50000", "arbitration", "claim", "10000"),
    ("100000", "arbitration", "claim", "10000"),
    ("500000", "arbitration", "claim", "30000"),
    ("2000000", "arbitration", "claim", "85000"),
    ("20000000", "arbitration", "claim", "425000"),
    ("10000000000", "arbitration", "claim", "10000000"),
    ("50000", "general", "claim", "4000"),
    ("400000", "general", "claim", "12500"),
    ("2000000", "general", "claim", "35000"),
    ("10000000000", "general", "claim", "900000"),
    ("50000", "general", "order", "2000"),
    ("500000", "arbitration", "order", "15000"),
])
def test_state_duty_scales(price, court, procedure, expected):
    assert pc.state_duty(D(price), court, procedure)["amount"] == D(expected)


def test_demo_claims_seeded(demo):
    claim = Claim.objects.get(subsystem=demo, contract=lease(demo))
    assert claim.status == Claim.Status.LAWSUIT and claim.correspondence_id and claim.document_id
    assert Correspondence.objects.get(pk=claim.correspondence_id).direction == Correspondence.Direction.OUT
    suit = Lawsuit.objects.get(subsystem=demo)
    assert suit.status == Lawsuit.Status.ACCEPTED and suit.court_kind == Lawsuit.CourtKind.ARBITRATION
    assert suit.state_duty == D(10000) and suit.duty_exempt and suit.hearings.count() == 1
    assert Claim.objects.get(subsystem=demo, contract=servitude(demo)).status == Claim.Status.DRAFT


def test_debtors_and_documents(demo):
    today = timezone.localdate()
    rows = pc.debtors(demo, today)
    numbers = {r["contract"].number for r in rows}
    assert lease(demo).number in numbers and servitude(demo).number in numbers
    row = next(r for r in rows if r["contract"] == lease(demo))
    assert row["debt"] > 0 and row["overdue_days"] > 0 and row["lawsuit"] is not None
    assert pc.debtors(demo, today, min_debt=D(10_000_000)) == []
    assert pc.debtors_xlsx(rows, today)[:2] == b"PK"
    page = pc.debtors_page(demo, today, per_page=1)
    assert page["count"] == len(rows) and page["debt"] == sum(r["debt"] for r in rows)
    assert [r["contract"] for r in page["rows"]] == [rows[0]["contract"]]
    assert page["rows"][0]["penalty"] == rows[0]["penalty"]
    tail = pc.debtors_page(demo, today, page=len(rows), per_page=1)
    assert tail["rows"][0]["contract"] == rows[-1]["contract"]
    dl = pc.save_debtor_list(demo, today, rows, {}, user=None)
    assert dl.rows.count() == len(rows)
    claim = Claim.objects.get(subsystem=demo, contract=lease(demo))
    from io import BytesIO

    from docx import Document

    text = "\n".join(p.text for p in Document(BytesIO(pc.claim_docx(claim))).paragraphs)
    assert claim.number in text and lease(demo).number in text and "ПРЕТЕНЗИЯ" in text and "{{" not in text
    suit = Lawsuit.objects.get(subsystem=demo)
    doc = Document(BytesIO(pc.lawsuit_docx(suit)))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "ИСКОВОЕ ЗАЯВЛЕНИЕ" in text and "Претензионный порядок соблюдён" in text and "освобождён" in text
    assert "{%" not in text and len(doc.tables) == 2
    assert pc.calc_xlsx(suit)[:2] == b"PK"


def test_pretrial_order_required_for_business(demo, lawyer):
    contract = servitude(demo)
    draft = contract.claims.get()
    with pytest.raises(pc.ClaimError, match="не направлена"):
        pc.create_lawsuit(contract, on_date=timezone.localdate(), claim=draft, user=lawyer)
    with pytest.raises(pc.ClaimError, match="претензионный порядок"):
        pc.create_lawsuit(contract, on_date=timezone.localdate(), user=lawyer)
    pc.mark_sent(draft, sent_at=timezone.localdate())
    with pytest.raises(pc.ClaimError, match="Срок ответа"):
        pc.create_lawsuit(contract, on_date=timezone.localdate(), user=lawyer)


def test_mass_claims_skip_rules(demo, lawyer):
    today = timezone.localdate()
    contracts = [lease(demo), servitude(demo)]
    batch = pc.mass_claims(demo, contracts, on_date=today, user=lawyer)
    assert batch.count == 1
    assert {s["reason"] for s in batch.skipped} == {"Идёт судебное разбирательство"}
    claim = batch.claims.get()
    assert claim.contract == servitude(demo) and claim.number.startswith(f"ПР-{today.year}-")
    pc.mark_sent(claim, sent_at=today)
    again = pc.mass_claims(demo, [servitude(demo)], on_date=today, user=lawyer)
    assert again.count == 0 and "срок ответа не истёк" in again.skipped[0]["reason"]
    high = pc.mass_claims(demo, [servitude(demo)], on_date=today, user=lawyer, min_total=D(10_000_000))
    assert high.count == 0
    assert pc.batch_zip(batch)[:2] == b"PK"
    assert ClaimBatch.objects.filter(subsystem=demo).count() == 3


def test_end_to_end_claim_lawsuit_decision_payment(demo, lawyer):
    """Просрочка → претензия → иск → решение (частично) → отражение в расчётах → ИП → оплата закрывает долг."""
    today = timezone.localdate()
    contract = servitude(demo)
    start = pc.debt_on(contract, today)
    assert start["debt"] > 0 and start["overdue_days"] > 0

    claim = contract.claims.get()
    pc.mark_sent(claim, sent_at=today - timedelta(days=40), tracking="35000000000001")
    assert claim.due_date == today - timedelta(days=10)
    pc.check_claim(claim, today)
    assert claim.status == Claim.Status.EXPIRED

    suit = pc.create_lawsuit(contract, on_date=today, user=lawyer)
    claim.refresh_from_db()
    assert suit.claim == claim and claim.status == Claim.Status.LAWSUIT
    assert suit.court_kind == Lawsuit.CourtKind.ARBITRATION and "Арбитражный суд" in suit.court_name
    assert suit.price == suit.debt + suit.penalty and suit.state_duty == D(10000)
    with pytest.raises(pc.ClaimError, match="уже идёт"):
        pc.create_lawsuit(contract, on_date=today, user=lawyer)

    pc.file_lawsuit(suit, filed_at=today)
    pc.accept_lawsuit(suit, accepted_at=today, case_number="А32-1/2026")
    hearing = pc.add_hearing(suit, starts_at=timezone.make_aware(datetime.combine(today, datetime.min.time())))
    nxt = pc.hearing_result(hearing, result="Отложено", next_at=timezone.make_aware(
        datetime.combine(today + timedelta(days=7), datetime.min.time())))
    assert nxt is not None and suit.hearings.count() == 2

    denied = D(1000)
    awarded_penalty = (suit.penalty / 2).quantize(D("0.01"))
    with pytest.raises(pc.ClaimError, match="больше заявленного"):
        pc.record_decision(suit, decided_at=today, result="won", awarded_debt=suit.debt + 1, awarded_penalty=D(0))
    decision = pc.record_decision(suit, decided_at=today, result=Lawsuit.Result.PARTIAL, awarded_debt=suit.debt - denied,
                                  awarded_penalty=awarded_penalty, awarded_costs=D(2500), user=lawyer)
    with pytest.raises(pc.ClaimError, match="вступления"):
        pc.apply_decision(decision)
    decision.effective_at = today
    decision.save()
    created = pc.apply_decision(decision, user=lawyer)
    kinds = {a.kind for a in created}
    assert {PropertyAccrual.Kind.ADJUSTMENT, PropertyAccrual.Kind.PENALTY_COURT, PropertyAccrual.Kind.COURT_COSTS} <= kinds
    assert kinds <= {PropertyAccrual.Kind.ADJUSTMENT, PropertyAccrual.Kind.PENALTY_COURT, PropertyAccrual.Kind.COURT_COSTS,
                     PropertyAccrual.Kind.PENALTY}
    balance = contract_balance(contract, today)
    assert balance["penalty_debt"] == pc.penalty_on(contract, today)["net"]
    with pytest.raises(pc.ClaimError, match="уже отражено"):
        pc.apply_decision(decision)
    court_ob = contract.obligations.get(kind=FinancialObligation.Kind.COURT)
    assert court_ob.accruals.get().amount == D(2500)
    after = pc.debt_on(contract, today)
    assert after["debt"] == start["debt"] - denied + D(2500)
    assert after["penalty"] == awarded_penalty

    enf = pc.add_enforcement(suit, writ_number="ФС № 000000001", writ_date=today, amount=after["debt"] + after["penalty"])
    suit.refresh_from_db()
    assert suit.status == Lawsuit.Status.ENFORCEMENT
    pc.enforcement_step(enf, Enforcement.Status.SENT, day=today, fssp_department="ОСП по Центральному округу")
    with pytest.raises(pc.ClaimError, match="номер исполнительного"):
        pc.enforcement_step(enf, Enforcement.Status.STARTED, day=today)
    pc.enforcement_step(enf, Enforcement.Status.STARTED, day=today, ip_number="12345/26/23039-ИП")
    with pytest.raises(pc.ClaimError, match="незавершённое"):
        pc.close_lawsuit(suit, closed_at=today)

    payment, _ = pay.create_payment(demo, {
        "date": today, "amount": after["debt"] + after["penalty"], "doc_number": "77001",
        "payer_name": contract.tenant.name, "payer_inn": contract.tenant.inn, "purpose": "Взыскание по ИП",
    })
    pay.allocate(payment, contract)
    final = pc.debt_on(contract, today)
    assert final["debt"] == 0 and final["penalty"] == 0
    assert pc.enforcement_collected(enf) == after["debt"] + after["penalty"]
    pc.enforcement_step(enf, Enforcement.Status.FINISHED, day=today)
    pc.close_lawsuit(suit, closed_at=today)
    suit.refresh_from_db()
    assert suit.status == Lawsuit.Status.CLOSED and suit.result == Lawsuit.Result.PARTIAL

    report = pc.summary(demo, today - timedelta(days=60), today)
    assert report["decisions"]["count"] == 1 and report["decisions"]["costs"] == D(2500)
    assert report["decisions"]["awarded"] == suit.debt - denied + awarded_penalty
    assert pc.summary_xlsx(report, pc.lawyer_load(demo))[:2] == b"PK"


def test_decision_without_continuing_penalty_pauses_it(demo, lawyer):
    today = timezone.localdate()
    contract = lease(demo)
    suit = Lawsuit.objects.get(subsystem=demo)
    decision = pc.record_decision(suit, decided_at=today, result=Lawsuit.Result.WON, awarded_debt=suit.debt,
                                  awarded_penalty=suit.penalty, effective_at=today, penalty_until_paid=False)
    pc.apply_decision(decision, user=lawyer)
    ob = contract.obligations.exclude(kind=FinancialObligation.Kind.COURT).get()
    assert ob.penalty_pauses and ob.penalty_pauses[-1]["to"] is None
    later = today + timedelta(days=30)
    assert compute(ob, later)["amount"] == compute(ob, today)["amount"]


def test_restructuring_pause_violation_and_completion(demo, lawyer):
    today = timezone.localdate()
    contract = servitude(demo)
    info = pc.debt_on(contract, today)
    total = info["debt"] + info["penalty"]
    with pytest.raises(pc.ClaimError, match="больше задолженности"):
        pc.create_restructuring(contract, kind=Restructuring.Kind.RESTRUCTURING, number="Р-1", signed_at=today,
                                items=[(today, total + 100)], user=lawyer)
    items = pc.split_schedule(total - D("0.01"), today + timedelta(days=10), 3)
    assert len(items) == 3 and sum(a for _, a in items) == total - D("0.01")
    r = pc.create_restructuring(contract, kind=Restructuring.Kind.RESTRUCTURING, number="Р-1", signed_at=today,
                                items=items, penalty_waived=D("0.01"), user=lawyer)
    assert pc.debt_on(contract, today)["penalty"] == info["penalty"] - D("0.01")
    ob = contract.obligations.get()
    assert ob.penalty_pauses[-1]["restructuring"] == r.pk
    with pytest.raises(pc.ClaimError, match="уже исполняется"):
        pc.create_restructuring(contract, kind=Restructuring.Kind.RESTRUCTURING, number="Р-2", signed_at=today,
                                items=items, user=lawyer)
    late_day = items[0][0] + timedelta(days=r.grace_days + 1)
    pc.check_restructuring(r, late_day)
    assert r.status == Restructuring.Status.VIOLATED
    ob.refresh_from_db()
    assert ob.penalty_pauses[-1]["to"] == (items[0][0] + timedelta(days=1)).isoformat()

    contract2 = lease(demo)
    info2 = pc.debt_on(contract2, today)
    r2 = pc.create_restructuring(contract2, kind=Restructuring.Kind.RESTRUCTURING, number="Р-3", signed_at=today,
                                 items=[(today + timedelta(days=5), info2["debt"])], pause_penalty=False, user=lawyer)
    payment, _ = pay.create_payment(demo, {"date": today + timedelta(days=1), "amount": info2["debt"], "doc_number": "9",
                                           "payer_name": contract2.tenant.name, "payer_inn": contract2.tenant.inn})
    pay.allocate(payment, contract2)
    pc.check_restructuring(r2, today + timedelta(days=2))
    assert r2.status == Restructuring.Status.COMPLETED


def test_claims_check_command(demo, capsys):
    call_command("property_claims_check", subsystem="property-krd")
    assert "претензий проверено" in capsys.readouterr().out


def test_pages_and_actions(client, demo, lawyer):
    login(client, "prop_legal")
    suit = Lawsuit.objects.get(subsystem=demo)
    claim = suit.claim
    draft = Claim.objects.get(subsystem=demo, status=Claim.Status.DRAFT)
    urls = [
        reverse("property-debtors"), reverse("property-debtors") + "?min_days=5&group=property",
        reverse("property-claims"), reverse("property-claims") + "?status=open&q=А-17",
        reverse("property-claim-detail", args=[claim.pk]), reverse("property-claim-detail", args=[draft.pk]),
        reverse("property-lawsuits"), reverse("property-lawsuits") + "?status=active",
        reverse("property-lawsuit-detail", args=[suit.pk]), reverse("property-hearings"),
        reverse("property-hearings") + "?mine=1", reverse("property-restructurings"),
        reverse("property-claims-report"), reverse("property-lawsuit-create", args=[draft.contract_id]),
        reverse("property-contract-detail", args=[suit.contract_id]) + "?tab=claims", reverse("property-hub"),
    ]
    for url in urls:
        assert client.get(url).status_code == 200, url
    for url in (reverse("property-debtors") + "?export=xlsx", reverse("property-claim-detail", args=[claim.pk]) + "?doc=docx",
                reverse("property-claim-detail", args=[claim.pk]) + "?doc=calc",
                reverse("property-lawsuit-detail", args=[suit.pk]) + "?doc=docx",
                reverse("property-claims-report") + "?export=xlsx"):
        assert client.get(url).content[:2] == b"PK", url

    response = client.post(reverse("property-claim-detail", args=[draft.pk]),
                           {"action": "sent", "day": timezone.localdate().isoformat(), "tracking": "123", "delivery": "post"})
    assert response.status_code == 302
    draft.refresh_from_db()
    assert draft.status == Claim.Status.SENT and draft.tracking == "123"

    response = client.post(reverse("property-debtors"), {"action": "claims", "contract": [suit.contract_id], "due_days": "30"})
    batch = ClaimBatch.objects.filter(subsystem=demo).latest("created_at")
    assert response.status_code == 302 and response.url == reverse("property-claim-batch", args=[batch.pk])
    assert client.get(response.url).status_code == 200
    assert client.get(response.url + "?export=zip").content[:2] == b"PK"

    today = timezone.localdate()
    response = client.post(reverse("property-lawsuit-detail", args=[suit.pk]), {
        "action": "decision", "instance": "first", "decided_at": today.isoformat(), "effective_at": today.isoformat(),
        "result": "won", "awarded_debt": str(suit.debt), "awarded_penalty": str(suit.penalty), "awarded_costs": "0",
        "duty_to_budget": "10000", "penalty_until_paid": "on",
    })
    assert response.status_code == 302
    decision = suit.decisions.get()
    client.post(reverse("property-lawsuit-detail", args=[suit.pk]), {"action": "apply", "decision": decision.pk})
    decision.refresh_from_db()
    assert decision.applied_at is not None
    response = client.post(reverse("property-restructurings"), {
        "contract": suit.contract_id, "kind": "settlement", "number": "МС-1", "signed_at": today.isoformat(),
        "months": "3", "first_due": (today + timedelta(days=10)).isoformat(), "grace_days": "5", "pause_penalty": "on",
        "lawsuit": suit.pk,
    })
    r = Restructuring.objects.get(subsystem=demo, number="МС-1")
    assert response.status_code == 302 and r.items.count() == 3
    suit.refresh_from_db()
    assert suit.result == Lawsuit.Result.SETTLED
    assert client.get(reverse("property-restructuring-detail", args=[r.pk])).status_code == 200


def test_access_rights(client, demo):
    login(client, "prop_lease")
    suit = Lawsuit.objects.get(subsystem=demo)
    assert client.get(reverse("property-lawsuits")).status_code == 200
    assert client.post(reverse("property-lawsuit-detail", args=[suit.pk]), {"action": "file"}).status_code == 403
    assert client.post(reverse("property-debtors"), {"action": "save"}).status_code == 403
    assert client.get(reverse("property-lawsuit-create", args=[suit.contract_id])).status_code == 403
    login(client, "prop_registry")
    assert client.get(reverse("property-claims")).status_code == 403

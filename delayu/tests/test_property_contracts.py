from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from delayu.models import Notification, Subsystem
from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import (
    CalcMethod,
    CalcParameter,
    CalcParameterValue,
    FinancialObligation,
    LeaseContract,
    PenaltyRule,
    PropertyAccrual,
)
from delayu.services import property_contracts as pc
from delayu.services import property_formula, property_indexation, property_installment
from delayu.services.property_accrual import (
    AccrualError,
    accrual_net,
    accrue,
    calc_period,
)
from delayu.services.property_penalty import accrue_penalty, compute
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

D = Decimal


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def _param(subsystem, code, points):
    p, _ = CalcParameter.objects.get_or_create(subsystem=subsystem, code=code, defaults={"name": code})
    p.values.all().delete()
    for day, value in points:
        CalcParameterValue.objects.create(parameter=p, valid_from=day, value=D(value))
    return p


def _contract(subsystem, *, date_from=date(2026, 1, 15), date_to=None, params=None, method=None, kind=None,
              penalty=None, obligation_to=None, number=""):
    mo = PropertySubject.objects.get(subsystem=subsystem, inn="2310032246")
    tenant = PropertySubject.objects.get(subsystem=subsystem, inn="2310900003")
    premise = PropertyObject.objects.get(subsystem=subsystem, legacy_id="demo-premise")
    contract = pc.create_contract(
        subsystem,
        fields={"number": number, "signed_at": date_from, "kind": kind or LeaseContract.Kind.LEASE_TREASURY,
                "lessor": mo, "tenant": tenant, "date_from": date_from, "date_to": date_to},
        items=[{"object": premise, "area": D("86.7")}],
        obligation={"method": method, "penalty_rule": penalty, "due_day": 10, "date_to": obligation_to},
        params=params if params is not None else {"annual_amount": "120000"},
    )
    pc.activate(contract)
    return contract


def _ob(contract):
    return contract.obligations.get()


# --- формулы ------------------------------------------------------------------

def test_formula_whitelist_and_decimal():
    assert property_formula.evaluate("area * base_rate * k1", {"area": D("86.7"), "base_rate": D(1500), "k1": D("1.2")}) == D("156060.00")
    assert property_formula.evaluate("max(a, 10) if a > 5 else 0", {"a": D(7)}) == D(10)
    assert property_formula.names("area * base_rate * k1") == {"area", "base_rate", "k1"}
    for bad in ("__import__('os')", "a.b", "open('x')", "[1, 2]", "a;b"):
        with pytest.raises(property_formula.FormulaError):
            property_formula.evaluate(bad, {"a": D(1)})
    with pytest.raises(property_formula.FormulaError):
        property_formula.evaluate("area * k9", {"area": D(1)})


# --- начисления -----------------------------------------------------------------

def test_partial_first_month_and_due_dates(demo):
    contract = _contract(demo)
    created = accrue(_ob(contract), date(2026, 2, 28))
    assert [(a.period_from, a.period_to, a.amount, a.due_date) for a in created] == [
        (date(2026, 1, 15), date(2026, 1, 31), D("5483.87"), date(2026, 1, 15)),
        (date(2026, 2, 1), date(2026, 2, 28), D("10000.00"), date(2026, 2, 10)),
    ]
    assert "17/31" in created[0].calc.text
    assert accrue(_ob(contract), date(2026, 2, 28)) == []


def test_method_formula_with_reference_change_inside_month(demo):
    _param(demo, "base_rate", [(date(2025, 1, 1), 1200), (date(2026, 3, 16), 2400)])
    method = CalcMethod.objects.create(subsystem=demo, code="t-area", name="Т", formula="area * base_rate",
                                       contract_params=[{"code": "area", "label": "Площадь"}])
    contract = _contract(demo, date_from=date(2026, 3, 1), method=method, params={"area": "10"})
    calc = calc_period(_ob(contract), date(2026, 3, 1), date(2026, 3, 31))
    # 12000/12 × 15/31 + 24000/12 × 16/31
    assert calc.amount == D("1516.13")
    assert len(calc.segments) == 2


def test_agreement_retro_creates_adjustments(demo):
    contract = _contract(demo, date_from=date(2026, 1, 1))
    accrue(_ob(contract), date(2026, 3, 31))
    _, adjustments = pc.add_agreement(
        contract, number="1", signed_at=date(2026, 4, 1), effective_from=date(2026, 2, 15),
        description="Увеличение платы", params={"annual_amount": "240000"},
    )
    assert sorted(a.amount for a in adjustments) == [D("5000.00"), D("10000.00")]
    feb = _ob(contract).accruals.get(kind=PropertyAccrual.Kind.PRINCIPAL, period_from=date(2026, 2, 1))
    assert accrual_net(feb) == D("15000.00")
    accrue(_ob(contract), date(2026, 4, 30))
    assert _ob(contract).accruals.get(period_from=date(2026, 4, 1), kind="principal").amount == D("20000.00")


def test_terminate_recalculates_tail(demo):
    contract = _contract(demo, date_from=date(2026, 1, 1))
    accrue(_ob(contract), date(2026, 4, 30))
    adjustments = pc.terminate(contract, day=date(2026, 3, 10), reason="Соглашение сторон")
    assert sorted(a.amount for a in adjustments) == [D("-10000.00"), D("-6774.19")]
    contract.refresh_from_db()
    assert contract.status == LeaseContract.Status.TERMINATED
    assert accrue(_ob(contract), date(2026, 6, 30)) == []


def test_contract_number_generated(demo):
    contract = _contract(demo)
    assert contract.number.startswith("А-2026-")


# --- пени ------------------------------------------------------------------------

def test_penalty_key_rate_change_and_moratorium(demo):
    _param(demo, "key_rate", [(date(2025, 1, 1), 21), (date(2026, 2, 1), 18)])
    rule = PenaltyRule.objects.create(subsystem=demo, code="t300", name="1/300", value=D(300))
    contract = _contract(demo, date_from=date(2026, 1, 1), obligation_to=date(2026, 1, 31), penalty=rule)
    ob = _ob(contract)
    accrue(ob, date(2026, 1, 31))
    # 10000 × 0,21/300 × 21 дн. + 10000 × 0,18/300 × 9 дн.
    assert compute(ob, date(2026, 2, 9))["amount"] == D("201.00")
    first = accrue_penalty(ob, date(2026, 2, 9))
    assert first.amount == D("201.00")
    assert accrue_penalty(ob, date(2026, 2, 9)) is None
    with pytest.raises(AccrualError, match="уже начислены по 09.02.2026"):
        accrue_penalty(ob, date(2026, 2, 5))
    back = accrue_penalty(ob, date(2026, 2, 5), allow_backdate=True)
    assert back.amount < 0 and back.due_date == date(2026, 2, 5)
    future = accrue_penalty(ob, timezone.localdate() + timedelta(days=40))
    assert future.due_date == timezone.localdate()
    rule.moratoriums = [["2026-01-20", "2026-02-01"]]
    rule.save()
    ob.refresh_from_db()
    assert compute(ob, date(2026, 2, 9))["amount"] == D("117.00")


def test_penalty_with_payments(demo):
    _param(demo, "key_rate", [(date(2025, 1, 1), 30)])
    rule = PenaltyRule.objects.create(subsystem=demo, code="t300b", name="1/300", value=D(300))
    contract = _contract(demo, date_from=date(2026, 1, 1), obligation_to=date(2026, 1, 31), penalty=rule)
    ob = _ob(contract)
    accrue(ob, date(2026, 1, 31))
    # долг 10000 с 11.01; 20.01 оплачено 6000 → с 21.01 долг 4000
    result = compute(ob, date(2026, 1, 30), payments=[(date(2026, 1, 20), D(6000))])
    assert result["amount"] == D("140.00")  # 10000 × 0,001 × 10 + 4000 × 0,001 × 10


# --- рассрочка 159-ФЗ ------------------------------------------------------------

def test_installment_schedule_and_early_repayment(demo):
    contract = _contract(demo, kind=LeaseContract.Kind.SALE_INSTALLMENT, date_from=date(2026, 1, 15), params={})
    ob = _ob(contract)
    ob.due_day = 15
    ob.save()
    rows = property_installment.create_schedule(ob, price=D(1200000), down_payment=D(0), months=12, rate=D(7),
                                                start=date(2026, 1, 15))
    assert len(rows) == 12
    assert rows[0].due_date == date(2026, 2, 15) and rows[0].principal == D(100000)
    assert rows[0].interest == D("7134.25")
    assert rows[-1].balance_after == 0
    assert ob.accruals.filter(kind="principal").count() == 12
    assert accrue(ob, date(2026, 12, 31)) == []
    early = property_installment.early_repayment(ob, date(2026, 4, 1))
    assert early.principal == D(1000000)
    assert early.interest == D("3260.27")
    assert ob.schedule.count() == 3
    net_principal = sum(accrual_net(a) for a in ob.accruals.filter(kind="principal", adjusts__isnull=True))
    assert net_principal == D(1200000)


# --- индексация --------------------------------------------------------------------

def test_indexation_apply_and_rollback(demo):
    contracts = [_contract(demo, date_from=date(2026, 1, 1)) for _ in range(2)]
    for c in contracts:
        accrue(_ob(c), date(2026, 4, 30))
    rows = property_indexation.preview(demo, param_code="annual_amount", coefficient=D("1.1"),
                                       effective_from=date(2026, 3, 1), filters={})
    ours = [r for r in rows if r["obligation"].contract in contracts]
    assert len(ours) == 2 and ours[0]["new"] == D("132000.00")
    run = property_indexation.apply(demo, param_code="annual_amount", coefficient=D("1.1"),
                                    effective_from=date(2026, 3, 1), filters={}, note="Тест")
    ob = _ob(contracts[0])
    march = ob.accruals.get(kind="principal", period_from=date(2026, 3, 1))
    assert accrual_net(march) == D("11000.00")
    property_indexation.rollback(run)
    assert accrual_net(march) == D("10000.00")
    run.refresh_from_db()
    assert run.status == "rolled_back"
    with pytest.raises(property_indexation.IndexationError):
        property_indexation.rollback(run)


# --- контроль сроков ------------------------------------------------------------------

def test_deadlines_notifications(demo):
    today = date(2026, 11, 12)
    _contract(demo, date_from=date(2026, 1, 1), date_to=date(2026, 11, 30))
    expired = _contract(demo, date_from=date(2026, 1, 1), date_to=date(2026, 6, 30))
    before = Notification.objects.count()
    stats = pc.check_deadlines(demo, today)
    expired.refresh_from_db()
    assert expired.status == LeaseContract.Status.EXPIRED
    assert stats["messages"] >= 1
    assert Notification.objects.count() - before == stats["sent"]
    again = pc.check_deadlines(demo, today)
    assert again["sent"] == 0


def test_free_use_has_no_obligation(demo):
    contract = _contract(demo, kind=LeaseContract.Kind.FREE_USE)
    assert not FinancialObligation.objects.filter(contract=contract).exists()

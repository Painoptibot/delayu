"""Сальдо и просроченная задолженность по договорам."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import DecimalField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.models_property_payments import PaymentAllocation

DEBT_KINDS = PropertyAccrual.DEBT_KINDS
LIVE = [LeaseContract.Status.ACTIVE, LeaseContract.Status.TERMINATED, LeaseContract.Status.EXPIRED]


def _sum(qs) -> Decimal:
    return qs.aggregate(s=Sum("amount"))["s"] or Decimal(0)


def obligation_balance(ob, on_date: date | None = None) -> dict:
    """По сроку оплаты (начисления) и дате поступления (оплаты) на дату; без даты — всего."""
    accruals = ob.accruals.all()
    allocations = ob.allocations.filter(cancelled_at__isnull=True)
    if on_date is not None:
        accruals = accruals.filter(due_date__lte=on_date)
        allocations = allocations.filter(payment__date__lte=on_date)
    accrued = _sum(accruals.filter(kind__in=DEBT_KINDS))
    paid = _sum(allocations.filter(kind=PaymentAllocation.Kind.DEBT))
    penalty = _sum(accruals.filter(kind__in=PropertyAccrual.PENALTY_KINDS))
    penalty_paid = _sum(allocations.filter(kind=PaymentAllocation.Kind.PENALTY))
    return {
        "accrued": accrued, "paid": paid, "debt": accrued - paid,
        "penalty": penalty, "penalty_paid": penalty_paid, "penalty_debt": penalty - penalty_paid,
    }


def contract_balance(contract: LeaseContract, on_date: date | None = None) -> dict:
    total = dict.fromkeys(("accrued", "paid", "debt", "penalty", "penalty_paid", "penalty_debt"), Decimal(0))
    for ob in contract.obligations.all():
        for key, value in obligation_balance(ob, on_date).items():
            total[key] += value
    return total


def balances_by_contract(contracts, on_date: date | None = None) -> dict[int, dict]:
    """contract_balance для набора договоров двумя групповыми запросами: {contract_id: сальдо}."""
    accruals = PropertyAccrual.objects.filter(obligation__contract__in=contracts)
    allocations = PaymentAllocation.objects.filter(obligation__contract__in=contracts, cancelled_at__isnull=True)
    if on_date is not None:
        accruals = accruals.filter(due_date__lte=on_date)
        allocations = allocations.filter(payment__date__lte=on_date)
    money = DecimalField(max_digits=18, decimal_places=2)
    zero = Value(Decimal(0), output_field=money)
    result: dict[int, dict] = {}

    def row(pk):
        return result.setdefault(pk, dict.fromkeys(("accrued", "paid", "debt", "penalty", "penalty_paid", "penalty_debt"),
                                                   Decimal(0)))

    for r in accruals.order_by().values("obligation__contract_id").annotate(
        accrued=Coalesce(Sum("amount", filter=Q(kind__in=DEBT_KINDS)), zero),
        penalty=Coalesce(Sum("amount", filter=Q(kind__in=PropertyAccrual.PENALTY_KINDS)), zero),
    ):
        b = row(r["obligation__contract_id"])
        b["accrued"], b["penalty"] = r["accrued"], r["penalty"]
    for r in allocations.order_by().values("obligation__contract_id").annotate(
        paid=Coalesce(Sum("amount", filter=Q(kind=PaymentAllocation.Kind.DEBT)), zero),
        penalty_paid=Coalesce(Sum("amount", filter=Q(kind=PaymentAllocation.Kind.PENALTY)), zero),
    ):
        b = row(r["obligation__contract_id"])
        b["paid"], b["penalty_paid"] = r["paid"], r["penalty_paid"]
    for b in result.values():
        b["debt"] = b["accrued"] - b["paid"]
        b["penalty_debt"] = b["penalty"] - b["penalty_paid"]
    return result


def with_debt(contracts, on_date: date):
    """Аннотация debt_on_date — то же, что contract_balance(...)["debt"], одним запросом на список договоров."""
    money = DecimalField(max_digits=18, decimal_places=2)
    accrued = (PropertyAccrual.objects.filter(contract=OuterRef("pk"), kind__in=DEBT_KINDS, due_date__lte=on_date)
               .order_by().values("contract_id").annotate(s=Sum("amount")).values("s"))
    paid = (PaymentAllocation.objects.filter(contract=OuterRef("pk"), cancelled_at__isnull=True,
                                             kind=PaymentAllocation.Kind.DEBT, payment__date__lte=on_date)
            .order_by().values("contract_id").annotate(s=Sum("amount")).values("s"))
    return contracts.annotate(debt_on_date=Coalesce(Subquery(accrued, output_field=money), Value(Decimal(0)), output_field=money)
                              - Coalesce(Subquery(paid, output_field=money), Value(Decimal(0)), output_field=money))


def overdue_by_contract(subsystem, today: date):
    """Договоры с долгом по платежам, срок которых истёк (срок оплаты раньше today)."""
    contracts = with_debt(LeaseContract.objects.filter(subsystem=subsystem, status__in=LIVE),
                          today - timedelta(days=1)).filter(debt_on_date__gt=0).prefetch_related("obligations")
    for contract in contracts:
        debt = contract_balance(contract, today - timedelta(days=1))["debt"]
        if debt > 0:
            yield contract, debt

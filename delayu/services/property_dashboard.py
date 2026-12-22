"""Данные рабочего стола контура: начисления и поступления по месяцам, задолженность по видам договоров."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.models_property_payments import Payment
from delayu.services.property_debt import LIVE, balances_by_contract

ZERO = Decimal(0)
MONTHS = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")


def _months(today: date, count: int = 12) -> list[date]:
    result, year, month = [], today.year, today.month
    for _ in range(count):
        result.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return result[::-1]


def _pct(value: Decimal, top: Decimal) -> int:
    return int(value / top * 100) if top > 0 else 0


def finance(subsystem, today: date | None = None) -> dict:
    """Начислено (основной платёж, без пени) по сроку оплаты и поступило по дате платежа — за 12 месяцев."""
    today = today or timezone.localdate()
    months = _months(today)
    start = months[0]
    accrued = dict(
        PropertyAccrual.objects.filter(contract__subsystem=subsystem, kind__in=PropertyAccrual.DEBT_KINDS,
                                       due_date__gte=start, due_date__lte=today)
        .annotate(m=TruncMonth("due_date")).order_by().values("m").annotate(s=Sum("amount")).values_list("m", "s")
    )
    paid = dict(
        Payment.objects.filter(subsystem=subsystem, date__gte=start, date__lte=today)
        .exclude(status=Payment.Status.REFUNDED)
        .annotate(m=TruncMonth("date")).order_by().values("m").annotate(s=Sum("amount")).values_list("m", "s")
    )
    rows = [{"label": f"{MONTHS[m.month - 1]} {m:%y}", "accrued": accrued.get(m) or ZERO, "paid": paid.get(m) or ZERO}
            for m in months]
    top = max([r["accrued"] for r in rows] + [r["paid"] for r in rows] + [ZERO])
    for r in rows:
        r["accrued_pct"], r["paid_pct"] = _pct(r["accrued"], top), _pct(r["paid"], top)

    contracts = LeaseContract.objects.filter(subsystem=subsystem, status__in=LIVE)
    kinds = dict(contracts.values_list("pk", "kind"))
    balances = balances_by_contract(contracts, today)
    groups: dict[str, Decimal] = {}
    debtors, penalty = 0, ZERO
    for pk, b in balances.items():
        debt = max(b["debt"], ZERO)
        penalty += max(b["penalty_debt"], ZERO)
        if debt > 0:
            debtors += 1
            groups[kinds[pk]] = groups.get(kinds[pk], ZERO) + debt
    labels = dict(LeaseContract.Kind.choices)
    debt_rows = sorted(({"label": labels.get(k, k), "amount": v} for k, v in groups.items()),
                       key=lambda r: r["amount"], reverse=True)
    debt_top = debt_rows[0]["amount"] if debt_rows else ZERO
    for r in debt_rows:
        r["pct"] = _pct(r["amount"], debt_top)
    return {
        "labels": [r["label"] for r in rows], "months": rows,
        "accrued_total": sum((r["accrued"] for r in rows), ZERO), "paid_total": sum((r["paid"] for r in rows), ZERO),
        "debt": sum(groups.values(), ZERO), "penalty": penalty, "debtors": debtors, "debt_groups": debt_rows,
    }

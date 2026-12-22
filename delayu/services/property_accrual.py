"""Начисления по финансовым обязательствам: расчёт периода, протокол, массовое начисление, перерасчёт.

Методика даёт годовой размер платы. Плата за месяц — 1/12 годовой; неполный месяц и
изменение условий внутри месяца считаются по дням: годовая / 12 × дни / дней в месяце.
Выставленное начисление не переписывается: перерасчёт оформляется корректировкой.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from delayu.models_property_contracts import (
    AccrualCalc,
    CalcParameterValue,
    FinancialObligation,
    LeaseContract,
    ObligationTerms,
    PropertyAccrual,
)
from delayu.services import property_formula

CENT = Decimal("0.01")
DEFAULT_FORMULA = "annual_amount"
PERIOD_MONTHS = {"month": 1, "quarter": 3, "half": 6, "year": 12}


class AccrualError(ValueError):
    pass


def money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def month_end(day: date) -> date:
    return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


def add_months(day: date, months: int) -> date:
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def period_start(day: date, periodicity: str) -> date:
    size = PERIOD_MONTHS[periodicity]
    month = (day.month - 1) // size * size + 1
    return date(day.year, month, 1)


def period_bounds(day: date, periodicity: str) -> tuple[date, date]:
    start = period_start(day, periodicity)
    return start, add_months(start, PERIOD_MONTHS[periodicity]) - timedelta(days=1)


def obligation_end(ob: FinancialObligation) -> date | None:
    ends = [d for d in (ob.date_to, ob.contract.end_date()) if d]
    return min(ends) if ends else None


def due_date_for(ob: FinancialObligation, start: date, end: date) -> date:
    if ob.due_rule == FinancialObligation.DueRule.ADVANCE:
        base = start
    else:
        base = add_months(date(end.year, end.month, 1), 1)
    due = date(base.year, base.month, min(ob.due_day, calendar.monthrange(base.year, base.month)[1]))
    return max(due, start)


def iter_periods(ob: FinancialObligation, until: date):
    """Периоды обязательства (календарные, обрезанные датами действия), начавшиеся не позже until."""
    end_limit = obligation_end(ob)
    cursor = ob.date_from
    while cursor <= until and (end_limit is None or cursor <= end_limit):
        start, end = period_bounds(cursor, ob.periodicity)
        start = max(start, ob.date_from)
        if end_limit:
            end = min(end, end_limit)
        yield start, end
        cursor = end + timedelta(days=1)


def terms_on(ob: FinancialObligation, day: date) -> dict:
    terms = [t for t in _terms(ob) if t.valid_from <= day]
    if not terms:
        raise AccrualError(f"Нет условий обязательства на {day:%d.%m.%Y}")
    return dict(terms[-1].params)


def _terms(ob):
    cache = getattr(ob, "_terms_cache", None)
    if cache is None:
        cache = list(ObligationTerms.objects.filter(obligation=ob).order_by("valid_from", "pk"))
        ob._terms_cache = cache
    return cache


def reference_values(subsystem, codes: set[str], day: date) -> dict:
    values = {}
    for code in codes:
        row = (
            CalcParameterValue.objects.filter(parameter__subsystem=subsystem, parameter__code=code, valid_from__lte=day)
            .order_by("-valid_from")
            .first()
        )
        if row is not None:
            values[code] = row.value
    return values


def _reference_change_points(subsystem, codes: set[str], start: date, end: date) -> set[date]:
    if not codes:
        return set()
    return set(
        CalcParameterValue.objects.filter(
            parameter__subsystem=subsystem, parameter__code__in=codes, valid_from__gt=start, valid_from__lte=end
        ).values_list("valid_from", flat=True)
    )


def formula_of(ob: FinancialObligation) -> str:
    return ob.method.formula if ob.method_id else DEFAULT_FORMULA


def annual_amount(ob: FinancialObligation, day: date) -> tuple[Decimal, dict]:
    formula = formula_of(ob)
    params = terms_on(ob, day)
    needed = property_formula.names(formula)
    values = {**reference_values(ob.contract.subsystem, needed - set(params), day), **params}
    used = {k: values.get(k) for k in sorted(needed)}
    return property_formula.evaluate(formula, values), used


@dataclass
class PeriodCalc:
    amount: Decimal
    segments: list
    text: str
    formula: str


def calc_period(ob: FinancialObligation, start: date, end: date) -> PeriodCalc:
    formula = formula_of(ob)
    ref_codes = property_formula.names(formula)
    term_points = {t.valid_from for t in _terms(ob) if start < t.valid_from <= end}
    points = term_points | _reference_change_points(ob.contract.subsystem, ref_codes, start, end)
    segments, total = [], Decimal(0)
    month_cursor = date(start.year, start.month, 1)
    while month_cursor <= end:
        m_from, m_to = max(month_cursor, start), min(month_end(month_cursor), end)
        days_in_month = calendar.monthrange(month_cursor.year, month_cursor.month)[1]
        cuts = sorted({m_from} | {p for p in points if m_from < p <= m_to})
        for i, seg_from in enumerate(cuts):
            seg_to = cuts[i + 1] - timedelta(days=1) if i + 1 < len(cuts) else m_to
            annual, used = annual_amount(ob, seg_from)
            days = (seg_to - seg_from).days + 1
            amount = annual / 12 * days / days_in_month
            total += amount
            segments.append({
                "from": seg_from.isoformat(), "to": seg_to.isoformat(), "days": days, "days_in_month": days_in_month,
                "annual": str(money(annual)), "amount": str(money(amount)),
                "values": {k: (str(v) if v is not None else None) for k, v in used.items()},
            })
        month_cursor = add_months(month_cursor, 1)
    total = money(total)
    lines = [f"Формула годового размера: {formula}"]
    for s in segments:
        vals = ", ".join(f"{k}={v}" for k, v in s["values"].items())
        lines.append(
            f"{_d(s['from'])}–{_d(s['to'])}: {vals}; годовая {s['annual']} / 12 × {s['days']}/{s['days_in_month']} = {s['amount']}"
        )
    lines.append(f"Итого за период: {total}")
    return PeriodCalc(total, segments, "\n".join(lines), formula)


def _d(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _create_accrual(ob, *, kind, start, end, due, amount, calc: PeriodCalc | None, user=None, adjusts=None, reason=""):
    from delayu.services.property_payments import posting_date

    accrual = PropertyAccrual.objects.create(
        obligation=ob, contract=ob.contract, kind=kind, period_from=start, period_to=end, due_date=due,
        posted_on=posting_date(ob.contract.subsystem, due), amount=amount, adjusts=adjusts, reason=reason, author=user,
    )
    if calc is not None:
        AccrualCalc.objects.create(accrual=accrual, formula=calc.formula, segments=calc.segments, text=calc.text)
    return accrual


@transaction.atomic
def accrue(ob: FinancialObligation, until: date, user=None) -> list[PropertyAccrual]:
    """Начисляет периоды, начавшиеся не позже until и ещё не начисленные."""
    ob = FinancialObligation.objects.select_for_update(of=("self",)).select_related("contract", "method").get(pk=ob.pk)
    if ob.kind == FinancialObligation.Kind.COURT or ob.schedule.exists() or ob.contract.status not in (LeaseContract.Status.ACTIVE, LeaseContract.Status.TERMINATED, LeaseContract.Status.EXPIRED):
        return []
    created = []
    for start, end in iter_periods(ob, until):
        if ob.accrued_to and end <= ob.accrued_to:
            continue
        if ob.accrued_to and start <= ob.accrued_to:
            start = ob.accrued_to + timedelta(days=1)
        calc = calc_period(ob, start, end)
        created.append(_create_accrual(
            ob, kind=PropertyAccrual.Kind.PRINCIPAL, start=start, end=end,
            due=due_date_for(ob, start, end), amount=calc.amount, calc=calc, user=user,
        ))
        ob.accrued_to = end
    ob.save(update_fields=["accrued_to"])
    return created


def accrual_net(accrual: PropertyAccrual) -> Decimal:
    adj = accrual.adjustments.aggregate(s=Sum("amount"))["s"] or Decimal(0)
    return accrual.amount + adj


@transaction.atomic
def recalc(ob: FinancialObligation, from_date: date, *, reason: str, user=None) -> list[PropertyAccrual]:
    """Пересчитывает начисленные периоды, заканчивающиеся не раньше from_date; разницу — корректировкой."""
    ob = FinancialObligation.objects.select_for_update(of=("self",)).select_related("contract", "method").get(pk=ob.pk)
    today = timezone.localdate()
    end_limit = obligation_end(ob)
    adjustments = []
    principals = ob.accruals.filter(kind=PropertyAccrual.Kind.PRINCIPAL, period_to__gte=from_date).order_by("period_from")
    for accrual in principals:
        start = max(accrual.period_from, ob.date_from)
        end = min(accrual.period_to, end_limit) if end_limit else accrual.period_to
        calc = calc_period(ob, start, end) if start <= end else PeriodCalc(Decimal(0), [], "Период вне срока действия: 0,00", formula_of(ob))
        diff = calc.amount - accrual_net(accrual)
        if diff:
            adjustments.append(_create_accrual(
                ob, kind=PropertyAccrual.Kind.ADJUSTMENT, start=accrual.period_from, end=accrual.period_to,
                due=max(accrual.due_date, today), amount=diff, calc=calc, user=user, adjusts=accrual, reason=reason,
            ))
    if end_limit and ob.accrued_to and ob.accrued_to > end_limit:
        ob.accrued_to = end_limit
        ob.save(update_fields=["accrued_to"])
    return adjustments


def recalc_for_parameter(subsystem, code: str, from_date: date, user=None) -> list[PropertyAccrual]:
    """Пересчёт начисленных периодов договоров, чья методика использует справочный параметр code."""
    adjustments = []
    obligations = FinancialObligation.objects.filter(
        contract__subsystem=subsystem, method__isnull=False, accrued_to__gte=from_date, schedule__isnull=True,
    ).select_related("method").distinct()
    for ob in obligations:
        if code in property_formula.names(ob.method.formula):
            adjustments += recalc(ob, from_date, reason=f"Изменение параметра «{code}» с {from_date:%d.%m.%Y}", user=user)
    return adjustments


def accrue_all(subsystem, until: date, user=None) -> dict:
    stats = {"obligations": 0, "accruals": 0, "amount": Decimal(0), "errors": []}
    obligations = FinancialObligation.objects.filter(
        contract__subsystem=subsystem, contract__status=LeaseContract.Status.ACTIVE
    ).select_related("contract", "method")
    for ob in obligations:
        try:
            created = accrue(ob, until, user)
        except (AccrualError, property_formula.FormulaError) as exc:
            stats["errors"].append(f"{ob.contract}: {exc}")
            continue
        stats["obligations"] += 1
        stats["accruals"] += len(created)
        stats["amount"] += sum((a.amount for a in created), Decimal(0))
    return stats


def contract_totals(contract: LeaseContract) -> dict:
    qs = contract.accruals.all()
    by_kind = {k: Decimal(0) for k in PropertyAccrual.Kind.values}
    for kind, total in qs.values_list("kind").annotate(s=Sum("amount")).values_list("kind", "s"):
        by_kind[kind] = total or Decimal(0)
    return {"by_kind": by_kind, "total": sum(by_kind.values(), Decimal(0))}

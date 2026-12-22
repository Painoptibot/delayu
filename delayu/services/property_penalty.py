"""Пени по финансовому обязательству: по дням просрочки, ставка на каждый день, мораторий.

Оплаты гасят задолженность в хронологии сроков (сначала самые ранние начисления).
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from delayu.models_property_contracts import (
    CalcParameterValue,
    FinancialObligation,
    PenaltyRule,
    PropertyAccrual,
)
from delayu.services.property_accrual import AccrualError, _create_accrual, money

KEY_RATE_CODE = "key_rate"


class PenaltyError(ValueError):
    pass


def payments_for(ob: FinancialObligation) -> list[tuple[date, Decimal]]:
    """Оплаты по основному долгу обязательства: (дата, сумма)."""
    try:
        from delayu.services.property_payments import principal_payments
    except ImportError:
        return []
    return principal_payments(ob)


def _in_moratorium(day: date, rule: PenaltyRule) -> bool:
    for start, end in rule.moratoriums or []:
        if date.fromisoformat(start) <= day < date.fromisoformat(end):
            return True
    return False


class _Rates:
    def __init__(self, rule: PenaltyRule, subsystem):
        self.rule = rule
        self.points: list[tuple[date, Decimal]] = []
        if rule.kind == PenaltyRule.Kind.KEY_RATE_FRACTION:
            self.points = list(
                CalcParameterValue.objects.filter(parameter__subsystem=subsystem, parameter__code=KEY_RATE_CODE)
                .order_by("valid_from")
                .values_list("valid_from", "value")
            )

    def daily(self, day: date) -> Decimal:
        if self.rule.kind == PenaltyRule.Kind.PERCENT_PER_DAY:
            return self.rule.value / 100
        index = bisect_right(self.points, (day, Decimal("Infinity"))) - 1
        if index < 0:
            raise PenaltyError(f"Нет значения ключевой ставки ЦБ на {day:%d.%m.%Y} (параметр «{KEY_RATE_CODE}»)")
        return self.points[index][1] / 100 / self.rule.value


def _paused(day: date, pauses) -> bool:
    for p in pauses:
        if date.fromisoformat(p["from"]) <= day and (not p.get("to") or day < date.fromisoformat(p["to"])):
            return True
    return False


def _breaks(rule: PenaltyRule, pauses, rates: _Rates) -> list[date]:
    """Дни, с которых может измениться ставка или мораторий: смены ставки, границы мораториев и приостановок."""
    points = {day for day, _ in rates.points}
    for start, end in rule.moratoriums or []:
        points |= {date.fromisoformat(start), date.fromisoformat(end)}
    for p in pauses:
        points.add(date.fromisoformat(p["from"]))
        if p.get("to"):
            points.add(date.fromisoformat(p["to"]))
    return sorted(points)


def debt_schedule(ob: FinancialObligation, payments=None) -> list[dict]:
    """Долги по срокам оплаты и их погашение оплатами в хронологии: [{due, amount, period, repaid: [(дата, сумма)]}]."""
    debts = []
    # уменьшение начисления корректировкой снижает долг с исходного срока; доначисление — новый долг со своим сроком
    debt_kinds = [PropertyAccrual.Kind.PRINCIPAL, PropertyAccrual.Kind.INTEREST, PropertyAccrual.Kind.OPENING]
    for accrual in ob.accruals.filter(kind__in=debt_kinds).order_by("due_date", "pk").prefetch_related("adjustments"):
        period = f"{accrual.period_from:%d.%m.%Y}–{accrual.period_to:%d.%m.%Y}"
        net = accrual.amount
        for adj in accrual.adjustments.all():
            if adj.amount < 0:
                net += adj.amount
            else:
                debts.append({"due": adj.due_date, "amount": adj.amount, "period": f"{period} (доначисление)"})
        if net > 0:
            debts.append({"due": accrual.due_date, "amount": net, "period": period})
    debts.sort(key=lambda d: d["due"])
    pays = sorted(payments if payments is not None else payments_for(ob))
    # погашение долгов оплатами в хронологии: для каждого долга — даты и суммы гашения
    pay_iter = [[d, a] for d, a in pays]
    for debt in debts:
        debt["repaid"] = []
        rest = debt["amount"]
        for p in pay_iter:
            if rest <= 0:
                break
            if p[1] <= 0:
                continue
            take = min(rest, p[1])
            p[1] -= take
            rest -= take
            debt["repaid"].append((p[0], take))
    return debts


def schedule_on(ob: FinancialObligation, on_date: date) -> list[dict]:
    """debt_schedule с оплатами по дату включительно — общий для unpaid_on и compute на эту дату."""
    return debt_schedule(ob, [(d, a) for d, a in payments_for(ob) if d <= on_date])


def unpaid_on(ob: FinancialObligation, on_date: date, debts: list[dict] | None = None) -> list[dict]:
    """Непогашенные на дату долги со сроком оплаты не позже даты: [{due, period, amount, rest}]."""
    rows = []
    for debt in debts if debts is not None else schedule_on(ob, on_date):
        if debt["due"] > on_date:
            continue
        rest = debt["amount"] - sum((a for _, a in debt["repaid"]), Decimal(0))
        if rest > 0:
            rows.append({"due": debt["due"], "period": debt["period"], "amount": debt["amount"], "rest": rest})
    return rows


def compute(ob: FinancialObligation, on_date: date, payments=None, debts: list[dict] | None = None) -> dict:
    """Пени на дату on_date включительно. Возвращает сумму и строки расчёта по интервалам.

    debts — готовый schedule_on(ob, on_date): оплаты после даты расчёта на пени по эту дату не влияют.
    """
    rule = ob.penalty_rule
    if rule is None:
        return {"amount": Decimal(0), "rows": []}
    if debts is None:
        debts = debt_schedule(ob, payments)
    pauses = ob.penalty_pauses or []
    rows, total = [], Decimal(0)
    rates = _Rates(rule, ob.contract.subsystem)
    breaks = _breaks(rule, pauses, rates)
    for debt in debts:
        start = debt["due"] + timedelta(days=1 + rule.grace_days)
        if start > on_date:
            continue
        events = sorted(debt["repaid"])
        balance = debt["amount"]
        day = start
        cursor_events = [(d + timedelta(days=1), a) for d, a in events]  # оплата в день d гасит пени со следующего дня
        idx = 0
        while day <= on_date and balance > 0:
            while idx < len(cursor_events) and cursor_events[idx][0] <= day:
                balance -= cursor_events[idx][1]
                idx += 1
            if balance <= 0:
                break
            next_change = on_date + timedelta(days=1)
            if idx < len(cursor_events):
                next_change = min(next_change, cursor_events[idx][0])
            # ставка и мораторий меняются только в точках breaks — идём от точки к точке, одинаковые отрезки объединяем
            seg_start, seg_rate, seg_mor, d = day, None, None, day
            while d < next_change:
                i = bisect_right(breaks, d)
                end = min(next_change, breaks[i]) if i < len(breaks) else next_change
                mor = _in_moratorium(d, rule) or _paused(d, pauses)
                rate = Decimal(0) if mor else rates.daily(d)
                if seg_rate is None:
                    seg_rate, seg_mor = rate, mor
                elif rate != seg_rate or mor != seg_mor:
                    total += _row(rows, debt, balance, seg_start, d - timedelta(days=1), seg_rate, seg_mor)
                    seg_start, seg_rate, seg_mor = d, rate, mor
                d = end
            total += _row(rows, debt, balance, seg_start, next_change - timedelta(days=1), seg_rate, seg_mor)
            day = next_change
    return {"amount": money(total), "rows": rows}


def _row(rows, debt, balance, start, end, rate, moratorium) -> Decimal:
    days = (end - start).days + 1
    amount = balance * rate * days
    rows.append({
        "period": debt["period"], "debt": str(money(balance)), "from": start.isoformat(), "to": end.isoformat(),
        "days": days, "rate": format(rate.normalize(), "f"), "moratorium": moratorium, "amount": str(money(amount)),
    })
    return amount


@transaction.atomic
def accrue_penalty(ob: FinancialObligation, on_date: date, user=None, *, allow_backdate: bool = False) -> PropertyAccrual | None:
    """Доначисляет пени до on_date: разница между расчётом и уже начисленными пени.

    Будущая дата заменяется текущей: оплаты до неё ещё не поступили. Дата раньше уже начисленных пени
    допускается только для приведения к решению суда (allow_backdate) — иначе получится обратная корректировка.
    """
    from delayu.services.property_accrual import PeriodCalc

    on_date = min(on_date, timezone.localdate())
    penalties = ob.accruals.filter(kind=PropertyAccrual.Kind.PENALTY)
    latest = penalties.aggregate(d=Max("due_date"))["d"]
    if latest and latest > on_date and not allow_backdate:
        raise AccrualError(f"Пени уже начислены по {latest:%d.%m.%Y}; начисление на более раннюю дату не выполняется")
    result = compute(ob, on_date)
    already = penalties.aggregate(s=Sum("amount"))["s"] or Decimal(0)
    diff = result["amount"] - already
    if not diff:
        return None
    if ob.penalty_rule is None:
        raise AccrualError("Не задано правило пени")
    lines = [f"Пени по правилу «{ob.penalty_rule.name}» на {on_date:%d.%m.%Y}"]
    for r in result["rows"]:
        mark = " (мораторий)" if r["moratorium"] else ""
        lines.append(f"Долг за {r['period']}: {r['debt']} × {r['rate']} × {r['days']} дн. ({r['from']}–{r['to']}){mark} = {r['amount']}")
    lines.append(f"Итого пени: {result['amount']}, ранее начислено {money(already)}, доначислено {money(diff)}")
    calc = PeriodCalc(diff, result["rows"], "\n".join(lines), "")
    first = min((date.fromisoformat(r["from"]) for r in result["rows"]), default=on_date)
    return _create_accrual(
        ob, kind=PropertyAccrual.Kind.PENALTY, start=first, end=on_date, due=on_date, amount=diff, calc=calc, user=user,
        reason=f"Пени на {on_date:%d.%m.%Y}",
    )


def accrue_penalty_all(subsystem, on_date: date, user=None) -> dict:
    stats = {"accruals": 0, "amount": Decimal(0), "errors": [], "on_date": min(on_date, timezone.localdate())}
    obligations = FinancialObligation.objects.filter(
        contract__subsystem=subsystem, penalty_rule__isnull=False
    ).select_related("contract", "penalty_rule")
    for ob in obligations:
        try:
            accrual = accrue_penalty(ob, on_date, user)
        except (AccrualError, PenaltyError) as exc:
            stats["errors"].append(f"{ob.contract}: {exc}")
            continue
        if accrual is not None:
            stats["accruals"] += 1
            stats["amount"] += accrual.amount
    return stats

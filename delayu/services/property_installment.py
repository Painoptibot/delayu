"""Рассрочка оплаты выкупной цены (ст. 5 Федерального закона № 159-ФЗ).

Основной долг — равными долями; проценты на остаток за фактические дни между платежами
по ставке, равной 1/3 ключевой ставки ЦБ на дату объявления о продаже.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from django.db import transaction

from delayu.models_property_contracts import (
    FinancialObligation,
    ObligationTerms,
    PaymentSchedule,
    PropertyAccrual,
)
from delayu.services.property_accrual import (
    CENT,
    PeriodCalc,
    _create_accrual,
    add_months,
    money,
)


class InstallmentError(ValueError):
    pass


def _year_days(year: int) -> int:
    return 366 if calendar.isleap(year) else 365


def interest_between(balance: Decimal, rate_percent: Decimal, start: date, end: date) -> Decimal:
    """Проценты на остаток за дни (start, end], с учётом високосных лет."""
    total, cursor = Decimal(0), start
    while cursor < end:
        seg_end = min(end, date(cursor.year + 1, 1, 1))
        total += balance * rate_percent / 100 * (seg_end - cursor).days / _year_days(cursor.year)
        cursor = seg_end
    return total


def build_rows(price: Decimal, down_payment: Decimal, months: int, rate: Decimal, start: date, due_day: int) -> list[dict]:
    if months <= 0:
        raise InstallmentError("Срок рассрочки — не меньше одного месяца")
    principal = price - down_payment
    if principal <= 0:
        raise InstallmentError("Сумма рассрочки должна быть больше нуля")
    part = (principal / months).quantize(CENT)
    rows, balance, previous = [], principal, start
    for n in range(1, months + 1):
        base = add_months(date(start.year, start.month, 1), n)
        due = date(base.year, base.month, min(due_day, calendar.monthrange(base.year, base.month)[1]))
        pay = balance if n == months else part
        interest = money(interest_between(balance, rate, previous, due))
        balance -= pay
        rows.append({"due": due, "principal": pay, "interest": interest, "balance": balance})
        previous = due
    return rows


@transaction.atomic
def create_schedule(ob: FinancialObligation, *, price: Decimal, down_payment: Decimal, months: int, rate: Decimal,
                    start: date, user=None) -> list[PaymentSchedule]:
    if ob.schedule.exists():
        raise InstallmentError("График уже сформирован")
    rows = build_rows(price, down_payment, months, rate, start, ob.due_day)
    ObligationTerms.objects.update_or_create(
        obligation=ob, valid_from=ob.date_from,
        defaults={"params": {"price": str(price), "down_payment": str(down_payment), "months": months, "rate": str(rate)},
                  "note": "Условия рассрочки", "author": user},
    )
    created = []
    if down_payment:
        _create_accrual(ob, kind=PropertyAccrual.Kind.PRINCIPAL, start=start, end=start, due=start, amount=down_payment,
                        calc=PeriodCalc(down_payment, [], f"Первоначальный платёж: {down_payment}", ""), user=user)
    prev_due = start
    for row in rows:
        created.append(PaymentSchedule.objects.create(
            obligation=ob, due_date=row["due"], principal=row["principal"], interest=row["interest"],
            balance_after=row["balance"],
        ))
        _accrue_row(ob, row, prev_due, rate, user)
        prev_due = row["due"]
    ob.accrued_to = rows[-1]["due"]
    ob.save(update_fields=["accrued_to"])
    return created


def _accrue_row(ob, row, prev_due, rate, user, note=""):
    text = (
        f"Основной долг по графику: {row['principal']}\n"
        f"Проценты: остаток {row['principal'] + row['balance']} × {rate}% × дни {prev_due:%d.%m.%Y}–{row['due']:%d.%m.%Y} = {row['interest']}"
    )
    if note:
        text = f"{note}\n{text}"
    _create_accrual(ob, kind=PropertyAccrual.Kind.PRINCIPAL, start=prev_due, end=row["due"], due=row["due"],
                    amount=row["principal"], calc=PeriodCalc(row["principal"], [], text, ""), user=user)
    if row["interest"]:
        _create_accrual(ob, kind=PropertyAccrual.Kind.INTEREST, start=prev_due, end=row["due"], due=row["due"],
                        amount=row["interest"], calc=PeriodCalc(row["interest"], [], text, ""), user=user)


@transaction.atomic
def early_repayment(ob: FinancialObligation, on_date: date, user=None) -> PaymentSchedule:
    """Досрочное погашение: остаток долга и проценты по дату погашения; будущие строки графика снимаются."""
    rows = list(ob.schedule.order_by("due_date", "pk"))
    if not rows:
        raise InstallmentError("Нет графика рассрочки")
    past = [r for r in rows if r.due_date <= on_date]
    future = [r for r in rows if r.due_date > on_date]
    if not future:
        raise InstallmentError("Все платежи по графику уже наступили")
    terms = ob.terms.order_by("valid_from").first()
    rate = Decimal(terms.params["rate"])
    balance = past[-1].balance_after if past else sum((r.principal for r in rows), Decimal(0))
    last_due = past[-1].due_date if past else ob.date_from
    interest = money(interest_between(balance, rate, last_due, on_date))
    future_ids = [r.pk for r in future]
    for accrual in ob.accruals.filter(kind__in=[PropertyAccrual.Kind.PRINCIPAL, PropertyAccrual.Kind.INTEREST],
                                       due_date__in=[r.due_date for r in future], adjusts__isnull=True):
        _create_accrual(ob, kind=PropertyAccrual.Kind.ADJUSTMENT, start=accrual.period_from, end=accrual.period_to,
                        due=accrual.due_date, amount=-accrual.amount, adjusts=accrual, user=user,
                        calc=PeriodCalc(-accrual.amount, [], "Снятие строки графика при досрочном погашении", ""),
                        reason=f"Досрочное погашение {on_date:%d.%m.%Y}")
    PaymentSchedule.objects.filter(pk__in=future_ids).delete()
    row = {"due": on_date, "principal": balance, "interest": interest, "balance": Decimal(0)}
    _accrue_row(ob, row, last_due, rate, user, note="Досрочное погашение")
    return PaymentSchedule.objects.create(
        obligation=ob, due_date=on_date, principal=balance, interest=interest, balance_after=Decimal(0), is_early=True
    )

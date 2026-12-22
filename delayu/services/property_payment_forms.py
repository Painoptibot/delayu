"""Печатные формы по платежам: запрос плательщику, заявка на возврат, платёжное поручение на возврат."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from delayu.models import Payment, PaymentRefund
from delayu.services.docx_render import money
from delayu.services.property_payments import settings_for
from delayu.services.property_templates import render

_UNITS = ("", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_UNITS_F = ("", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_TEENS = ("десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать",
          "семнадцать", "восемнадцать", "девятнадцать")
_TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто")
_HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот")
_SCALES = ((("рубль", "рубля", "рублей"), False), (("тысяча", "тысячи", "тысяч"), True),
           (("миллион", "миллиона", "миллионов"), False), (("миллиард", "миллиарда", "миллиардов"), False))


def _plural(n: int, forms) -> str:
    if 11 <= n % 100 <= 19:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def _triad(n: int, feminine: bool) -> list[str]:
    words = [_HUNDREDS[n // 100]]
    rest = n % 100
    if 10 <= rest <= 19:
        words.append(_TEENS[rest - 10])
    else:
        words += [_TENS[rest // 10], (_UNITS_F if feminine else _UNITS)[rest % 10]]
    return [w for w in words if w]


def amount_words(amount: Decimal) -> str:
    """Сумма прописью: «одна тысяча двести рублей 50 копеек»."""
    amount = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rubles, kopecks = int(amount), int((amount - int(amount)) * 100)
    parts, n, scale = [], rubles, 0
    if rubles == 0:
        parts = ["ноль рублей"]
    while n and scale < len(_SCALES):
        triad = n % 1000
        forms, feminine = _SCALES[scale]
        if triad:
            parts.insert(0, " ".join([*_triad(triad, feminine), _plural(triad, forms)]))
        elif scale == 0:
            parts.insert(0, "рублей")
        n //= 1000
        scale += 1
    text = " ".join(parts)
    return f"{text[:1].upper()}{text[1:]} {kopecks:02d} {_plural(kopecks, ('копейка', 'копейки', 'копеек'))}"


def _payment_rows(p: Payment) -> list[dict]:
    rows = [
        ("Дата поступления", f"{p.date:%d.%m.%Y}"),
        ("Сумма, руб.", money(p.amount)),
        ("Платёжный документ", f"№ {p.doc_number} от {p.doc_date:%d.%m.%Y}" if p.doc_date else (p.doc_number or "—")),
        ("Плательщик", p.payer_name or "—"),
        ("ИНН / КПП плательщика", f"{p.payer_inn or '—'} / {p.payer_kpp or '—'}"),
        ("КБК", p.kbk or "—"),
        ("ОКТМО", p.oktmo or "—"),
        ("УИН", p.uin or "—"),
        ("Назначение платежа", p.purpose or "—"),
    ]
    return [{"label": a, "value": b} for a, b in rows]


def payment_query_docx(payment: Payment) -> bytes:
    return render(payment.subsystem, "property_payment_query", {
        "payment": {"payer_name": payment.payer_name or "Плательщику", "payer_inn": payment.payer_inn},
        "rows": _payment_rows(payment), "today": timezone.localdate(),
    })


def _refund_context(refund: PaymentRefund) -> dict:
    p = refund.payment
    s = settings_for(p.subsystem)
    payee = {"name": s.payee_name or "—", "inn": s.payee_inn or "—", "kpp": s.payee_kpp or "—"}
    purpose = (f"Возврат излишне (ошибочно) уплаченных средств по платёжному документу № {p.doc_number or 'б/н'} "
               f"от {(p.doc_date or p.date):%d.%m.%Y}. {refund.reason}")
    return {
        "refund": {"number": refund.number, "date": refund.date, "amount": refund.amount, "reason": refund.reason},
        "payee": payee, "amount_text": amount_words(refund.amount), "purpose": purpose,
        "payment_rows": _payment_rows(p), "today": timezone.localdate(),
        "s": s,
    }


def refund_request_docx(refund: PaymentRefund) -> bytes:
    ctx = _refund_context(refund)
    p = refund.payment
    rows = [
        ("Сумма к возврату, руб.", f"{money(refund.amount)} ({ctx['amount_text']})"),
        ("Платёж", f"№ {p.doc_number or 'б/н'} от {(p.doc_date or p.date):%d.%m.%Y} на {money(p.amount)} руб."),
        ("Плательщик", f"{p.payer_name or '—'}{f', ИНН {p.payer_inn}' if p.payer_inn else ''}"),
        ("КБК", p.kbk or "—"),
        ("ОКТМО", p.oktmo or ctx["s"].default_oktmo or "—"),
        ("УИН", p.uin or "—"),
        ("Реквизиты получателя возврата", refund.recipient or "—"),
    ]
    ctx.pop("s")
    return render(p.subsystem, "property_refund_request", {**ctx, "rows": [{"label": a, "value": b} for a, b in rows]})


def payment_order_docx(refund: PaymentRefund) -> bytes:
    ctx = _refund_context(refund)
    s = ctx.pop("s")
    p = refund.payment
    rows = [
        ("Плательщик", f"{s.payee_name or '—'}, ИНН {s.payee_inn or '—'}, КПП {s.payee_kpp or '—'}"),
        ("Счёт плательщика (казначейский)", s.treasury_account or "—"),
        ("ЕКС / БИК", f"{s.corr_account or '—'} / {s.bik or '—'}"),
        ("Банк плательщика", s.bank_name or "—"),
        ("Получатель", f"{p.payer_name or '—'}{f', ИНН {p.payer_inn}' if p.payer_inn else ''}"),
        ("Реквизиты получателя", refund.recipient or "—"),
        ("КБК", p.kbk or "—"),
        ("ОКТМО", p.oktmo or s.default_oktmo or "—"),
    ]
    return render(p.subsystem, "property_payment_order", {**ctx, "rows": [{"label": a, "value": b} for a, b in rows]})


FORMS = {
    "query": ("property_payment_query", "Запрос плательщику"),
    "refund": ("property_refund_request", "Заявка на возврат"),
    "order": ("property_payment_order", "Платёжное поручение"),
}

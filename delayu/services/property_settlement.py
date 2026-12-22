"""Расчёты: оборотно-сальдовая ведомость, закрытие периода, свод расчётов по договору, акт сверки,
квитанция с QR-кодом (ГОСТ Р 56042-2014), отчёт о задолженности.

Обороты считаются по дате учёта: начисления — `posted_on`, оплаты — дата учёта разноски.
В закрытый период новые операции не попадают (переносятся на следующий день после закрытия),
поэтому сальдо закрытого периода не меняется.
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce

from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.models_property_payments import (
    PaymentAllocation,
    PeriodClosing,
    SettlementBalance,
)
from delayu.services.docx_render import money
from delayu.services.property_payments import PaymentError, closed_to, settings_for

DEBT_KINDS = set(PropertyAccrual.DEBT_KINDS)
ZERO = Decimal(0)
GROUPS = {
    "land": ("Аренда земельных участков", [LeaseContract.Kind.LEASE_LAND_MO, LeaseContract.Kind.LEASE_LAND_UNDIV]),
    "property": ("Аренда имущества", [LeaseContract.Kind.LEASE_TREASURY, LeaseContract.Kind.LEASE_HOLDER]),
    "nto": ("Размещение НТО", [LeaseContract.Kind.NTO]),
    "servitude": ("Сервитуты", [LeaseContract.Kind.SERVITUDE]),
    "sale": ("Купля-продажа с рассрочкой", [LeaseContract.Kind.SALE_INSTALLMENT]),
    "actual": ("Фактическое пользование", [LeaseContract.Kind.ACTUAL_USE]),
}


def _accruals(subsystem):
    return PropertyAccrual.objects.filter(contract__subsystem=subsystem).annotate(d=Coalesce("posted_on", "due_date"))


def _allocations(subsystem):
    return PaymentAllocation.objects.filter(contract__subsystem=subsystem, cancelled_at__isnull=True)


def _key(row):
    return row["contract"], row["obligation__kbk"] or ""


def _bucket():
    return {"debt_acc": ZERO, "debt_paid": ZERO, "pen_acc": ZERO, "pen_paid": ZERO}


def _collect(subsystem, *, before: date | None = None, start: date | None = None, end: date | None = None, contracts=None):
    """Суммы по (договор, КБК): до даты (строго раньше before) или за период [start; end]."""
    acc = _accruals(subsystem)
    alloc = _allocations(subsystem)
    if contracts is not None:
        acc = acc.filter(contract__in=contracts)
        alloc = alloc.filter(contract__in=contracts)
    if before is not None:
        acc, alloc = acc.filter(d__lt=before), alloc.filter(posted_on__lt=before)
    else:
        acc, alloc = acc.filter(d__gte=start, d__lte=end), alloc.filter(posted_on__gte=start, posted_on__lte=end)
    out = defaultdict(_bucket)
    for row in acc.values("contract", "obligation__kbk", "kind").annotate(s=Sum("amount")):
        field = "debt_acc" if row["kind"] in DEBT_KINDS else "pen_acc"
        out[_key(row)][field] += row["s"]
    for row in alloc.values("contract", "obligation__kbk", "kind").annotate(s=Sum("amount")):
        field = "debt_paid" if row["kind"] == PaymentAllocation.Kind.DEBT else "pen_paid"
        out[_key(row)][field] += row["s"]
    return out


def osv(subsystem, start: date, end: date, *, group: str = "", kbk: str = "") -> dict:
    """Оборотно-сальдовая ведомость по договорам и КБК."""
    contracts = LeaseContract.objects.filter(subsystem=subsystem)
    if group in GROUPS:
        contracts = contracts.filter(kind__in=GROUPS[group][1])
    opening = _collect(subsystem, before=start, contracts=contracts)
    turnover = _collect(subsystem, start=start, end=end, contracts=contracts)
    keys = set(opening) | set(turnover)
    if kbk:
        keys = {k for k in keys if k[1] == kbk}
    by_id = LeaseContract.objects.select_related("tenant").in_bulk({k[0] for k in keys})
    rows, totals = [], defaultdict(Decimal)
    for key in sorted(keys, key=lambda k: (by_id[k[0]].number, k[1])):
        o, t = opening.get(key, _bucket()), turnover.get(key, _bucket())
        row = {
            "contract": by_id[key[0]], "kbk": key[1],
            "open_debt": o["debt_acc"] - o["debt_paid"], "accrued": t["debt_acc"], "paid": t["debt_paid"],
            "open_pen": o["pen_acc"] - o["pen_paid"], "pen_accrued": t["pen_acc"], "pen_paid": t["pen_paid"],
        }
        row["close_debt"] = row["open_debt"] + row["accrued"] - row["paid"]
        row["close_pen"] = row["open_pen"] + row["pen_accrued"] - row["pen_paid"]
        if not any(row[f] for f in ("open_debt", "accrued", "paid", "open_pen", "pen_accrued", "pen_paid")):
            continue
        rows.append(row)
        for f in ("open_debt", "accrued", "paid", "close_debt", "open_pen", "pen_accrued", "pen_paid", "close_pen"):
            totals[f] += row[f]
    return {"rows": rows, "totals": dict(totals), "start": start, "end": end}


def osv_xlsx(data: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "ОСВ"
    ws.append([f"Оборотно-сальдовая ведомость с {data['start']:%d.%m.%Y} по {data['end']:%d.%m.%Y}"])
    ws.append(["Договор", "Контрагент", "ИНН", "КБК", "Сальдо на начало", "Начислено", "Оплачено", "Сальдо на конец",
               "Пени на начало", "Пени начислено", "Пени оплачено", "Пени на конец"])
    for r in data["rows"]:
        c = r["contract"]
        ws.append([c.number, c.tenant.name, c.tenant.inn, r["kbk"], r["open_debt"], r["accrued"], r["paid"], r["close_debt"],
                   r["open_pen"], r["pen_accrued"], r["pen_paid"], r["close_pen"]])
    t = data["totals"]
    ws.append(["Итого", "", "", "", *(t.get(f, ZERO) for f in ("open_debt", "accrued", "paid", "close_debt", "open_pen",
                                                             "pen_accrued", "pen_paid", "close_pen"))])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- закрытие периода -----------------------------------------------------------------

@transaction.atomic
def close_period(subsystem, day: date, *, user=None, note: str = "") -> PeriodClosing:
    last = closed_to(subsystem)
    if last and day <= last:
        raise PaymentError(f"Период уже закрыт по {last:%d.%m.%Y}")
    closing = PeriodClosing.objects.create(subsystem=subsystem, closed_to=day, author=user, note=note)
    for (contract_id, kbk), b in _collect(subsystem, before=day + timedelta(days=1)).items():
        SettlementBalance.objects.create(
            closing=closing, contract_id=contract_id, kbk=kbk, accrued=b["debt_acc"], paid=b["debt_paid"],
            debt=b["debt_acc"] - b["debt_paid"], penalty_accrued=b["pen_acc"], penalty_paid=b["pen_paid"],
            penalty_debt=b["pen_acc"] - b["pen_paid"],
        )
    return closing


def reopen_last(subsystem) -> date:
    closing = PeriodClosing.objects.filter(subsystem=subsystem).order_by("-closed_to").first()
    if closing is None:
        raise PaymentError("Закрытых периодов нет")
    day = closing.closed_to
    closing.delete()
    return day


def verify_closing(closing: PeriodClosing) -> list[str]:
    """Сверка зафиксированного сальдо с текущим расчётом на ту же дату."""
    current = _collect(closing.subsystem, before=closing.closed_to + timedelta(days=1))
    diffs = []
    stored = {(b.contract_id, b.kbk): b for b in closing.balances.select_related("contract")}
    for key in set(current) | set(stored):
        b, c = stored.get(key), current.get(key, _bucket())
        debt = c["debt_acc"] - c["debt_paid"]
        pen = c["pen_acc"] - c["pen_paid"]
        if b is None or b.debt != debt or b.penalty_debt != pen:
            name = b.contract.number if b else str(LeaseContract.objects.get(pk=key[0]).number)
            diffs.append(f"{name} (КБК {key[1] or '—'}): зафиксировано {b.debt if b else 0} / {b.penalty_debt if b else 0}, "
                         f"сейчас {debt} / {pen}")
    return diffs


# --- свод расчётов и акт сверки -------------------------------------------------------------

def statement(contract: LeaseContract, start: date, end: date) -> dict:
    """Хронология начислений и оплат за период с нарастающим сальдо."""
    subsystem = contract.subsystem
    opening = _bucket()
    for b in _collect(subsystem, before=start, contracts=[contract]).values():
        for k in opening:
            opening[k] += b[k]
    debt, pen = opening["debt_acc"] - opening["debt_paid"], opening["pen_acc"] - opening["pen_paid"]
    events = []
    accruals = (_accruals(subsystem).filter(contract=contract, d__gte=start, d__lte=end)
                .select_related("adjusts").order_by("d", "pk"))
    for a in accruals:
        label = a.get_kind_display()
        if a.kind == PropertyAccrual.Kind.ADJUSTMENT:
            label = f"Корректировка: {a.reason}" if a.reason else "Корректировка"
        text = f"{label} за {a.period_from:%d.%m.%Y}–{a.period_to:%d.%m.%Y}, срок {a.due_date:%d.%m.%Y}"
        events.append((a.d, 0, a.pk, text, a.amount, ZERO, a.kind in PropertyAccrual.PENALTY_KINDS))
    allocations = (_allocations(subsystem).filter(contract=contract, posted_on__gte=start, posted_on__lte=end)
                   .select_related("payment").order_by("posted_on", "pk"))
    for al in allocations:
        p = al.payment
        text = f"Оплата{' п/п № ' + p.doc_number if p.doc_number else ''} от {p.date:%d.%m.%Y} ({al.get_kind_display().lower()})"
        events.append((al.posted_on, 1, al.pk, text, ZERO, al.amount, al.kind == PaymentAllocation.Kind.PENALTY))
    rows, totals = [], {"accrued": ZERO, "paid": ZERO, "pen_accrued": ZERO, "pen_paid": ZERO}
    for day, _, _, text, accrued, paid, is_pen in sorted(events, key=lambda e: e[:3]):
        if is_pen:
            pen += accrued - paid
            totals["pen_accrued"] += accrued
            totals["pen_paid"] += paid
        else:
            debt += accrued - paid
            totals["accrued"] += accrued
            totals["paid"] += paid
        rows.append({"date": day, "text": text, "accrued": accrued, "paid": paid, "debt": debt, "penalty": pen, "is_penalty": is_pen})
    return {
        "contract": contract, "start": start, "end": end, "rows": rows, "totals": totals,
        "opening": {"debt": opening["debt_acc"] - opening["debt_paid"], "penalty": opening["pen_acc"] - opening["pen_paid"]},
        "closing": {"debt": debt, "penalty": pen},
    }


def statement_xlsx(data: dict) -> bytes:
    from openpyxl import Workbook

    c = data["contract"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Свод расчётов"
    ws.append([f"Свод расчётов по договору {c.number} от {c.signed_at:%d.%m.%Y}, {c.tenant.name}"])
    ws.append([f"Период с {data['start']:%d.%m.%Y} по {data['end']:%d.%m.%Y}"])
    ws.append(["Дата", "Операция", "Начислено", "Оплачено", "Сальдо долга", "Сальдо пени"])
    ws.append(["", "Сальдо на начало", "", "", data["opening"]["debt"], data["opening"]["penalty"]])
    for r in data["rows"]:
        ws.append([r["date"], r["text"], r["accrued"] or None, r["paid"] or None, r["debt"], r["penalty"]])
    t = data["totals"]
    ws.append(["", "Обороты (долг)", t["accrued"], t["paid"]])
    ws.append(["", "Обороты (пени)", t["pen_accrued"], t["pen_paid"]])
    ws.append(["", "Сальдо на конец", "", "", data["closing"]["debt"], data["closing"]["penalty"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def reconciliation_docx(contract: LeaseContract, start: date, end: date) -> bytes:
    from delayu.services.property_templates import render

    data = statement(contract, start, end)
    total = data["closing"]["debt"] + data["closing"]["penalty"]
    ctx = {
        "start": f"{start:%d.%m.%Y}", "end": f"{end:%d.%m.%Y}",
        "contract": {"number": contract.number, "signed_at": f"{contract.signed_at:%d.%m.%Y}", "kind": contract.get_kind_display()},
        "lessor": contract.lessor.name, "tenant": contract.tenant.name, "tenant_inn": contract.tenant.inn,
        "opening": data["opening"],
        "rows": [{"date": f"{r['date']:%d.%m.%Y}", "text": r["text"], "accrued": money(r["accrued"]) if r["accrued"] else "",
                  "paid": money(r["paid"]) if r["paid"] else ""} for r in data["rows"]],
        "totals": {"accrued": data["totals"]["accrued"] + data["totals"]["pen_accrued"],
                   "paid": data["totals"]["paid"] + data["totals"]["pen_paid"]},
        "closing": {**data["closing"], "total": total, "total_positive": total > 0},
    }
    return render(contract.subsystem, "property_reconciliation", ctx)


# --- квитанция ------------------------------------------------------------------------------

def qr_payload(contract: LeaseContract, amount: Decimal, purpose: str, *, kbk: str = "", uin: str = "") -> str:
    """Строка платёжного QR-кода по ГОСТ Р 56042-2014 (кодировка UTF-8, признак «2»)."""
    s = settings_for(contract.subsystem)
    ob = contract.obligations.order_by("pk").first()
    fields = [
        ("Name", s.payee_name), ("PersonalAcc", s.treasury_account), ("BankName", s.bank_name), ("BIC", s.bik),
        ("CorrespAcc", s.corr_account), ("PayeeINN", s.payee_inn), ("KPP", s.payee_kpp),
        ("CBC", kbk or (ob.kbk if ob else "")), ("OKTMO", (ob.oktmo if ob and ob.oktmo else s.default_oktmo)),
        ("Sum", str(int((amount * 100).quantize(Decimal(1))))), ("Purpose", purpose),
        ("PayerINN", contract.tenant.inn), ("UIN", uin),
    ]
    return "ST00012|" + "|".join(f"{k}={str(v).replace('|', ' ')}" for k, v in fields if v)


def receipt_pdf(contract: LeaseContract, amount: Decimal, purpose: str, *, uin: str = "") -> bytes:
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from delayu.invest.base import _passport_pdf_fonts

    regular, bold = _passport_pdf_fonts()
    s = settings_for(contract.subsystem)
    ob = contract.obligations.order_by("pk").first()
    payload = qr_payload(contract, amount, purpose, uin=uin)
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 20 * mm
    pdf.setFont(bold, 13)
    pdf.drawString(20 * mm, y, "Извещение / квитанция на оплату")
    y -= 10 * mm
    lines = [
        ("Получатель", s.payee_name or "— заполните в настройках расчётов —"),
        ("ИНН / КПП", f"{s.payee_inn or '—'} / {s.payee_kpp or '—'}"),
        ("Казначейский счёт", s.treasury_account or "—"),
        ("Банк", f"{s.bank_name or '—'}, БИК {s.bik or '—'}"),
        ("ЕКС", s.corr_account or "—"),
        ("КБК", (ob.kbk if ob else "") or "—"),
        ("ОКТМО", (ob.oktmo if ob and ob.oktmo else s.default_oktmo) or "—"),
        ("УИН", uin or "0"),
        ("Плательщик", f"{contract.tenant.name}, ИНН {contract.tenant.inn or '—'}"),
        ("Назначение", purpose),
        ("Сумма", f"{money(amount)} руб."),
    ]
    for label, value in lines:
        pdf.setFont(regular, 9)
        pdf.drawString(20 * mm, y, label)
        pdf.setFont(bold if label == "Сумма" else regular, 10)
        pdf.drawString(55 * mm, y, str(value)[:95])
        y -= 6.5 * mm
    widget = QrCodeWidget(payload, barLevel="M")
    x1, y1, x2, y2 = widget.getBounds()
    size = 45 * mm
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, pdf, width - 20 * mm - size, height - 20 * mm - size)
    pdf.setFont(regular, 8)
    pdf.drawString(width - 20 * mm - size, height - 25 * mm - size, "QR-код для оплаты (ГОСТ Р 56042-2014)")
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


# --- задолженность --------------------------------------------------------------------------

def debt_report(subsystem, on_date: date, *, group: str = "") -> dict:
    """Задолженность и переплата по договорам на дату: начисления со сроком до даты, оплаты по дату поступления."""
    from delayu.services.property_debt import balances_by_contract

    contracts = LeaseContract.objects.filter(subsystem=subsystem).select_related("tenant").order_by("number")
    if group in GROUPS:
        contracts = contracts.filter(kind__in=GROUPS[group][1])
    groups = {code: {"label": label, "debt": ZERO, "overpaid": ZERO, "penalty": ZERO, "count": 0}
              for code, (label, _) in GROUPS.items()}
    kind_group = {kind: code for code, (_, kinds) in GROUPS.items() for kind in kinds}
    balances = balances_by_contract(contracts.order_by().values("pk"), on_date)
    rows = []
    for c in contracts.filter(pk__in=list(balances)):
        b = balances[c.pk]
        if not (b["debt"] or b["penalty_debt"]):
            continue
        rows.append({"contract": c, **b})
        g = groups.get(kind_group.get(c.kind))
        if g is None:
            continue
        if b["debt"] > 0:
            g["debt"] += b["debt"]
            g["count"] += 1
        else:
            g["overpaid"] -= b["debt"]
        g["penalty"] += b["penalty_debt"]
    rows.sort(key=lambda r: r["debt"] + r["penalty_debt"], reverse=True)
    return {
        "rows": rows, "groups": [g for g in groups.values() if g["debt"] or g["overpaid"] or g["penalty"]],
        "receivable": sum((r["debt"] for r in rows if r["debt"] > 0), ZERO),
        "payable": sum((-r["debt"] for r in rows if r["debt"] < 0), ZERO),
        "penalty": sum((r["penalty_debt"] for r in rows), ZERO), "on_date": on_date,
    }


def debt_xlsx(data: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Задолженность"
    ws.append([f"Задолженность по договорам на {data['on_date']:%d.%m.%Y}"])
    ws.append(["Договор", "Вид", "Контрагент", "ИНН", "Начислено", "Оплачено", "Долг (+) / переплата (−)", "Пени к оплате"])
    for r in data["rows"]:
        c = r["contract"]
        ws.append([c.number, c.get_kind_display(), c.tenant.name, c.tenant.inn, r["accrued"], r["paid"], r["debt"], r["penalty_debt"]])
    ws.append([])
    ws.append(["Дебиторская задолженность", data["receivable"]])
    ws.append(["Кредиторская задолженность (переплата)", data["payable"]])
    ws.append(["Пени к оплате", data["penalty"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

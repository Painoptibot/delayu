"""Платежи: загрузка выписок, сопоставление с договором, разноска, уточнение, возврат.

Сопоставление: УИН начисления → договор; ИНН плательщика + номер договора в назначении;
ИНН + единственный действующий договор; иначе — очередь ручной разноски.
Разноска по договору — в порядке погашения из настроек контура; остаток — аванс по основному долгу.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from delayu.models_property_contracts import (
    FinancialObligation,
    LeaseContract,
    PropertyAccrual,
)
from delayu.models_property_payments import (
    Payment,
    PaymentAllocation,
    PaymentClarification,
    PaymentImport,
    PaymentRefund,
    PeriodClosing,
    PropertySettings,
)

DEBT_KINDS = PropertyAccrual.DEBT_KINDS
ACTIVE = Q(cancelled_at__isnull=True)
LIVE_CONTRACT = [LeaseContract.Status.ACTIVE, LeaseContract.Status.TERMINATED, LeaseContract.Status.EXPIRED]


class PaymentError(ValueError):
    pass


# --- настройки и закрытый период -------------------------------------------------------

def settings_for(subsystem) -> PropertySettings:
    obj, _ = PropertySettings.objects.get_or_create(subsystem=subsystem)
    return obj


def closed_to(subsystem) -> date | None:
    return PeriodClosing.objects.filter(subsystem=subsystem).order_by("-closed_to").values_list("closed_to", flat=True).first()


def posting_date(subsystem, day: date) -> date:
    """Дата учёта операции: в закрытый период ничего не попадает — переносится на день после закрытия."""
    last = closed_to(subsystem)
    return max(day, last + timedelta(days=1)) if last else day


# --- суммы ------------------------------------------------------------------------------

def _sum(qs, field="amount") -> Decimal:
    return qs.aggregate(s=Sum(field))["s"] or Decimal(0)


def allocated_total(payment: Payment) -> Decimal:
    return _sum(payment.allocations.filter(ACTIVE))


def refunded_total(payment: Payment) -> Decimal:
    return _sum(payment.refunds.exclude(status=PaymentRefund.Status.REJECTED))


def free_amount(payment: Payment) -> Decimal:
    return payment.amount - allocated_total(payment) - refunded_total(payment)


def debt_accrued(ob: FinancialObligation) -> Decimal:
    return _sum(ob.accruals.filter(kind__in=DEBT_KINDS))


def debt_paid(ob: FinancialObligation) -> Decimal:
    return _sum(ob.allocations.filter(ACTIVE, kind=PaymentAllocation.Kind.DEBT))


def penalty_accrued(ob: FinancialObligation) -> Decimal:
    return _sum(ob.accruals.filter(kind__in=PropertyAccrual.PENALTY_KINDS))


def penalty_paid(ob: FinancialObligation) -> Decimal:
    return _sum(ob.allocations.filter(ACTIVE, kind=PaymentAllocation.Kind.PENALTY))


def principal_payments(ob: FinancialObligation) -> list[tuple[date, Decimal]]:
    """Оплаты основного долга по фактической дате поступления — для расчёта пени."""
    rows = (
        ob.allocations.filter(ACTIVE, kind=PaymentAllocation.Kind.DEBT)
        .values("payment__date").annotate(s=Sum("amount")).order_by("payment__date")
    )
    return [(r["payment__date"], r["s"]) for r in rows]


def update_status(payment: Payment) -> Payment:
    allocated, refunded = allocated_total(payment), refunded_total(payment)
    if refunded and refunded >= payment.amount:
        status = Payment.Status.REFUNDED
    elif allocated + refunded >= payment.amount:
        status = Payment.Status.ALLOCATED
    elif allocated:
        status = Payment.Status.PARTIAL
    else:
        status = Payment.Status.UNALLOCATED
    if status != payment.status:
        payment.status = status
        payment.save(update_fields=["status"])
    return payment


# --- создание платежей --------------------------------------------------------------------

def fingerprint(data: dict) -> str:
    key = "|".join(str(data.get(k) or "") for k in ("doc_number", "doc_date", "date", "amount", "payer_inn", "uin"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def create_payment(subsystem, data: dict, *, source=None, user=None) -> tuple[Payment, bool]:
    data = {**data, "amount": Decimal(str(data["amount"])).quantize(Decimal("0.01"))}
    if data["amount"] <= 0:
        raise PaymentError("Сумма платежа должна быть больше нуля")
    fp = fingerprint(data)
    existing = Payment.objects.filter(subsystem=subsystem, fingerprint=fp).first()
    if existing:
        return existing, False
    fields = {k: data.get(k) or "" for k in ("doc_number", "payer_name", "payer_inn", "payer_kpp", "kbk", "oktmo", "uin", "purpose")}
    payment = Payment.objects.create(
        subsystem=subsystem, source=source, date=data["date"], doc_date=data.get("doc_date"), amount=data["amount"],
        fingerprint=fp, author=user, **fields,
    )
    return payment, True


# --- разбор файлов ------------------------------------------------------------------------

def _date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007
        except ValueError:
            continue
    raise PaymentError(f"Не распознана дата «{text}»")


def _amount(value) -> Decimal:
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise PaymentError(f"Не распознана сумма «{value}»") from exc


def parse_client_bank(content: bytes) -> list[dict]:
    """Формат обмена с клиент-банком (1CClientBankExchange): секции «СекцияДокумент»."""
    for enc in ("cp1251", "utf-8"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if "1CClientBankExchange" not in text[:200]:
        raise PaymentError("Файл не в формате 1CClientBankExchange")
    rows, current = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("СекцияДокумент"):
            current = {}
        elif line == "КонецДокумента" and current is not None:
            rows.append(current)
            current = None
        elif current is not None and "=" in line:
            key, value = line.split("=", 1)
            current[key.strip()] = value.strip()
    result = []
    for n, doc in enumerate(rows, start=1):
        received = doc.get("ДатаПоступило") or doc.get("ДатаСписано") or doc.get("Дата")
        try:
            result.append({
                "line": n, "date": _date(received), "doc_date": _date(doc.get("Дата")), "doc_number": doc.get("Номер", ""),
                "amount": _amount(doc.get("Сумма")), "payer_name": doc.get("Плательщик1") or doc.get("Плательщик", ""),
                "payer_inn": doc.get("ПлательщикИНН", ""), "payer_kpp": doc.get("ПлательщикКПП", ""),
                "kbk": doc.get("ПоказательКБК", ""), "oktmo": doc.get("ОКАТО", ""),
                "uin": "" if doc.get("Код", "").strip() in ("", "0") else doc["Код"].strip(),
                "purpose": doc.get("НазначениеПлатежа", ""),
            })
        except PaymentError as exc:
            result.append({"line": n, "error": str(exc)})
    return result


TABLE_COLUMNS = {
    "date": ("дата поступления", "дата", "дата зачисления"),
    "doc_number": ("номер пп", "номер п/п", "номер документа", "номер"),
    "doc_date": ("дата пп", "дата п/п", "дата документа"),
    "amount": ("сумма",),
    "payer_name": ("плательщик", "наименование плательщика"),
    "payer_inn": ("инн плательщика", "инн"),
    "payer_kpp": ("кпп плательщика", "кпп"),
    "kbk": ("кбк",),
    "oktmo": ("октмо",),
    "uin": ("уин",),
    "purpose": ("назначение платежа", "назначение"),
}


def _table_rows(content: bytes, filename: str) -> list[list]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        return [list(r) for r in wb.active.iter_rows(values_only=True)]
    text = content.decode("utf-8-sig", errors="strict") if content[:3] == b"\xef\xbb\xbf" else None
    if text is None:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            text = content.decode("cp1251")
    dialect = csv.Sniffer().sniff(text[:2000], delimiters=";,\t")
    return list(csv.reader(io.StringIO(text), dialect))


def parse_table(content: bytes, filename: str) -> list[dict]:
    rows = _table_rows(content, filename)
    header_idx, mapping = None, {}
    for i, row in enumerate(rows[:10]):
        names = [str(c or "").strip().lower() for c in row]
        found = {}
        for field, aliases in TABLE_COLUMNS.items():
            for alias in aliases:
                if alias in names and names.index(alias) not in found.values():
                    found[field] = names.index(alias)
                    break
        if "date" in found and "amount" in found:
            header_idx, mapping = i, found
            break
    if header_idx is None:
        raise PaymentError("Не найдена строка заголовков: нужны как минимум столбцы «Дата» и «Сумма»")
    result = []
    for n, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if not any(c not in (None, "") for c in row):
            continue
        def get(f, row=row):
            return row[mapping[f]] if f in mapping and mapping[f] < len(row) else None

        try:
            item = {"line": n, "date": _date(get("date")), "amount": _amount(get("amount")), "doc_date": _date(get("doc_date"))}
        except PaymentError as exc:
            result.append({"line": n, "error": str(exc)})
            continue
        for f in ("doc_number", "payer_name", "payer_inn", "payer_kpp", "kbk", "oktmo", "uin", "purpose"):
            value = get(f)
            item[f] = "" if value is None else str(value).strip()
        if item["date"] is None:
            result.append({"line": n, "error": "Нет даты"})
            continue
        result.append(item)
    return result


@transaction.atomic
def import_statement(subsystem, content: bytes, filename: str, user=None) -> PaymentImport:
    digest = hashlib.sha256(content).hexdigest()
    previous = PaymentImport.objects.filter(subsystem=subsystem, file_hash=digest).first()
    if previous:
        raise PaymentError(f"Этот файл уже загружен: {previous}")
    is_client_bank = b"1CClientBankExchange" in content[:200]
    rows = parse_client_bank(content) if is_client_bank else parse_table(content, filename)
    batch = PaymentImport.objects.create(
        subsystem=subsystem, file_name=filename[:255], file_hash=digest, author=user,
        file_format=PaymentImport.Format.CLIENT_BANK if is_client_bank else PaymentImport.Format.TABLE,
    )
    protocol, dates = [], []
    for row in rows:
        batch.total += 1
        if row.get("error"):
            protocol.append(f"Строка {row['line']}: {row['error']}")
            continue
        try:
            payment, created = create_payment(subsystem, row, source=batch, user=user)
        except PaymentError as exc:
            protocol.append(f"Строка {row['line']}: {exc}")
            continue
        if not created:
            batch.duplicates += 1
            protocol.append(f"Строка {row['line']}: повтор ранее загруженного платежа ({payment})")
            continue
        batch.created += 1
        batch.amount += payment.amount
        dates.append(payment.date)
        result = auto_allocate(payment, user=user)
        if result:
            batch.allocated += 1
        else:
            protocol.append(f"Строка {row['line']}: в очередь ручной разноски — {payment.match_rule}")
    if dates:
        batch.period_from, batch.period_to = min(dates), max(dates)
    batch.protocol = "\n".join(protocol)
    batch.save()
    return batch


# --- сопоставление и разноска -----------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"[\s№N#]+", "", (text or "").upper())


def match_contract(payment: Payment) -> tuple[LeaseContract | None, str]:
    subsystem = payment.subsystem
    live = LeaseContract.objects.filter(subsystem=subsystem, status__in=LIVE_CONTRACT)
    if payment.uin:
        accrual = PropertyAccrual.objects.filter(contract__subsystem=subsystem, uin=payment.uin).select_related("contract").first()
        if accrual:
            return accrual.contract, "УИН начисления"
    if not payment.payer_inn:
        return None, "нет ИНН плательщика"
    own = list(live.filter(tenant__inn=payment.payer_inn))
    if not own:
        return None, f"нет договоров с ИНН {payment.payer_inn}"
    purpose = _norm(payment.purpose)
    by_number = [c for c in own if _norm(c.number) and _norm(c.number) in purpose]
    if len(by_number) == 1:
        return by_number[0], "ИНН и номер договора в назначении"
    if len(by_number) > 1:
        by_number.sort(key=lambda c: len(_norm(c.number)), reverse=True)
        if len(_norm(by_number[0].number)) > len(_norm(by_number[1].number)):
            return by_number[0], "ИНН и номер договора в назначении"
        return None, "в назначении несколько договоров"
    active = [c for c in own if c.status == LeaseContract.Status.ACTIVE]
    if len(active) == 1:
        return active[0], "ИНН и единственный действующий договор"
    return None, f"у плательщика {len(own)} договоров, номер в назначении не найден"


def auto_allocate(payment: Payment, user=None) -> list[PaymentAllocation]:
    contract, rule = match_contract(payment)
    payment.match_rule = rule
    if contract is None:
        payment.save(update_fields=["match_rule"])
        return []
    try:
        return allocate(payment, contract, user=user, auto=True, rule=rule)
    except PaymentError as exc:
        payment.match_rule = f"{rule}: {exc}"
        payment.save(update_fields=["match_rule"])
        return []


@transaction.atomic
def allocate(payment: Payment, contract: LeaseContract, *, amount: Decimal | None = None, user=None, auto=False,
             rule="", order: str | None = None) -> list[PaymentAllocation]:
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if contract.subsystem_id != payment.subsystem_id:
        raise PaymentError("Договор другого контура")
    obligations = list(contract.obligations.order_by("pk"))
    if not obligations:
        raise PaymentError("По договору нет платы")
    available = free_amount(payment)
    amount = available if amount is None else Decimal(amount)
    if amount <= 0 or amount > available:
        raise PaymentError(f"Сумма разноски должна быть от 0,01 до свободного остатка {available}")
    order = order or settings_for(payment.subsystem).allocation_order
    debt_first = order == "principal_first"
    steps = [PaymentAllocation.Kind.DEBT, PaymentAllocation.Kind.PENALTY]
    if not debt_first:
        steps.reverse()
    posted = posting_date(payment.subsystem, payment.date)
    created, rest = [], amount
    for kind in steps:
        for ob in obligations:
            if rest <= 0:
                break
            if kind == PaymentAllocation.Kind.DEBT:
                open_amount = debt_accrued(ob) - debt_paid(ob)
            else:
                open_amount = penalty_accrued(ob) - penalty_paid(ob)
            take = min(rest, open_amount)
            if take > 0:
                created.append(PaymentAllocation.objects.create(
                    payment=payment, contract=contract, obligation=ob, kind=kind, amount=take, posted_on=posted,
                    auto=auto, rule=rule, author=user,
                ))
                rest -= take
    if rest > 0:
        created.append(PaymentAllocation.objects.create(
            payment=payment, contract=contract, obligation=obligations[0], kind=PaymentAllocation.Kind.DEBT, amount=rest,
            posted_on=posted, auto=auto, rule=(rule + "; аванс").strip("; "), author=user,
        ))
    payment.contract = contract
    if rule:
        payment.match_rule = rule
    payment.save(update_fields=["contract", "match_rule"])
    update_status(payment)
    return created


@transaction.atomic
def cancel_allocation(allocation: PaymentAllocation, *, user=None, reason: str) -> PaymentAllocation:
    if allocation.cancelled_at:
        raise PaymentError("Разноска уже отменена")
    last = closed_to(allocation.payment.subsystem)
    if last and allocation.posted_on <= last:
        raise PaymentError(f"Разноска учтена в закрытом периоде (по {last:%d.%m.%Y}); отмените закрытие периода")
    if not reason:
        raise PaymentError("Укажите причину отмены")
    allocation.cancelled_at = timezone.now()
    allocation.cancelled_by = user
    allocation.cancel_reason = reason[:512]
    allocation.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
    payment = allocation.payment
    if not payment.allocations.filter(ACTIVE).exists():
        payment.contract = None
        payment.save(update_fields=["contract"])
    update_status(payment)
    return allocation


def cancel_all(payment: Payment, *, user=None, reason: str) -> int:
    count = 0
    for allocation in payment.allocations.filter(ACTIVE):
        cancel_allocation(allocation, user=user, reason=reason)
        count += 1
    return count


def _next_number(model, subsystem, prefix: str, day: date) -> str:
    count = model.objects.filter(payment__subsystem=subsystem, date__year=day.year).count() + 1
    return f"{prefix}-{day.year}-{count:05d}"


@transaction.atomic
def clarify(payment: Payment, *, reason: str, contract: LeaseContract | None = None, kbk: str | None = None,
            oktmo: str | None = None, uin: str | None = None, user=None) -> PaymentClarification:
    """Уточнение принадлежности: разноска отменяется и выполняется заново по новым реквизитам."""
    if not reason:
        raise PaymentError("Укажите основание уточнения")
    payment.refresh_from_db()
    old = {"contract": str(payment.contract or ""), "kbk": payment.kbk, "oktmo": payment.oktmo, "uin": payment.uin}
    cancel_all(payment, user=user, reason=f"Уточнение платежа: {reason}")
    payment.refresh_from_db()
    for field, value in (("kbk", kbk), ("oktmo", oktmo), ("uin", uin)):
        if value is not None:
            setattr(payment, field, value)
    payment.save(update_fields=["kbk", "oktmo", "uin"])
    if contract is not None:
        allocate(payment, contract, user=user, rule="уточнение")
    payment.refresh_from_db()
    new = {"contract": str(payment.contract or ""), "kbk": payment.kbk, "oktmo": payment.oktmo, "uin": payment.uin}
    today = timezone.localdate()
    return PaymentClarification.objects.create(
        payment=payment, number=_next_number(PaymentClarification, payment.subsystem, "УТ", today), date=today,
        old_values=old, new_values=new, reason=reason, author=user,
    )


@transaction.atomic
def create_refund(payment: Payment, *, amount: Decimal, reason: str, recipient: str = "", user=None) -> PaymentRefund:
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    available = free_amount(payment)
    if amount <= 0 or amount > available:
        raise PaymentError(f"Вернуть можно не больше свободного остатка платежа: {available}. "
                           "Если сумма разнесена — сначала отмените разноску.")
    today = timezone.localdate()
    refund = PaymentRefund.objects.create(
        payment=payment, number=_next_number(PaymentRefund, payment.subsystem, "ВЗ", today), date=today, amount=amount,
        reason=reason, recipient=recipient, author=user,
    )
    update_status(payment)
    return refund


REFUND_FLOW = {
    PaymentRefund.Status.DRAFT: {PaymentRefund.Status.APPROVED, PaymentRefund.Status.REJECTED},
    PaymentRefund.Status.APPROVED: {PaymentRefund.Status.PAID, PaymentRefund.Status.REJECTED},
}


def set_refund_status(refund: PaymentRefund, status: str, day: date | None = None) -> PaymentRefund:
    if status not in REFUND_FLOW.get(refund.status, set()):
        raise PaymentError(f"Из статуса «{refund.get_status_display()}» нельзя перейти в выбранный")
    refund.status = status
    if status == PaymentRefund.Status.PAID:
        refund.paid_at = day or timezone.localdate()
    refund.save(update_fields=["status", "paid_at"])
    update_status(refund.payment)
    return refund


def unallocated(subsystem):
    return Payment.objects.filter(subsystem=subsystem, status__in=[Payment.Status.UNALLOCATED, Payment.Status.PARTIAL])

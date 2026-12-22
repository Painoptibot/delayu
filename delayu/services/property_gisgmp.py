"""ГИС ГМП: УИН начислений, передача начислений, уточнение и аннулирование, приём платежей и квитирование.

УИН администратора начислений — 20 цифр: 8 цифр УРН участника (шестизначный
шестнадцатеричный УРН в десятичной записи), 11 цифр номера начисления и
контрольный разряд (веса 1–10, при остатке 10 — веса со сдвигом на 2, при
повторном 10 — 0). Сумма в сообщениях — в копейках.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.utils import timezone
from lxml import etree

from delayu.models_property import PropertySubject
from delayu.models_property_contracts import PropertyAccrual
from delayu.models_property_integrations import PropertyExchange
from delayu.models_property_payments import Payment, PaymentImport
from delayu.services import property_payments
from delayu.services.property_smev import (
    Reply,
    find,
    findall,
    local,
    send_and_poll,
    settings_for,
    text,
)

NS = "urn://delayu/property/gisgmp/2.0"
PACKAGE = 100
CHARGE_KINDS = ("principal", "penalty", "interest", "court_costs")
STATUS = {
    "sent": "Передано, ждём ответа",
    "accepted": "Принято ГИС ГМП",
    "rejected": "Отклонено ГИС ГМП",
    "cancelled": "Аннулировано",
    "partial": "Оплачено частично",
    "paid": "Оплачено (сквитировано)",
}
CHANGE = {"clarify": "2", "cancel": "3"}
PERSON_DOC = {"passport": "01", "snils": "14"}


class GisGmpError(ValueError):
    pass


def _g(tag: str) -> str:
    return f"{{{NS}}}{tag}"


# --- УИН и идентификатор плательщика --------------------------------------------------------------

def check_digit(digits: str) -> str:
    def weighted(shift: int) -> int:
        return sum(int(d) * ((i + shift) % 10 + 1) for i, d in enumerate(digits)) % 11

    rest = weighted(0)
    if rest == 10:
        rest = weighted(2)
    return "0" if rest == 10 else str(rest)


def valid_uin(uin: str) -> bool:
    return bool(re.fullmatch(r"\d{20}|\d{25}", uin or "")) and check_digit(uin[:-1]) == uin[-1]


def urn_digits(urn: str) -> str:
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", urn or ""):
        raise GisGmpError("В настройках интеграций не указан УРН участника ГИС ГМП (6 знаков)")
    return f"{int(urn, 16):08d}"


def make_uin(urn: str, number: int) -> str:
    body = urn_digits(urn) + f"{number % 10**11:011d}"
    return body + check_digit(body)


def payer_identifier(subject: PropertySubject) -> str:
    inn, kpp = (subject.inn or "").strip(), (subject.kpp or "").strip()
    if subject.kind in (PropertySubject.Kind.LEGAL, PropertySubject.Kind.PUBLIC):
        if len(inn) == 10 and len(kpp) == 9:
            return f"2{inn}{kpp}"
        raise GisGmpError(f"{subject}: для организации нужны ИНН (10 цифр) и КПП")
    if subject.kind == PropertySubject.Kind.ENTREPRENEUR:
        if len(inn) == 12:
            return f"4{inn}"
        raise GisGmpError(f"{subject}: для предпринимателя нужен ИНН (12 цифр)")
    if subject.kind == PropertySubject.Kind.PERSON:
        doc = re.sub(r"\D", "", subject.identity_document or "")
        if len(doc) == 10:
            return f"1{PERSON_DOC['passport']}{doc}"
        snils = re.sub(r"\D", "", subject.snils or "")
        if len(snils) == 11:
            return f"1{PERSON_DOC['snils']}{snils}"
        raise GisGmpError(f"{subject}: для физического лица нужен паспорт (серия и номер) или СНИЛС")
    raise GisGmpError(f"{subject}: начисления иностранным лицам передаются вручную")


def payer_inn(identifier: str) -> tuple[str, str]:
    if identifier.startswith("2") and len(identifier) == 20:
        return identifier[1:11], identifier[11:]
    if identifier.startswith("4") and len(identifier) == 13:
        return identifier[1:], ""
    return "", ""


# --- начисления ----------------------------------------------------------------------------------

def charge_amount(accrual: PropertyAccrual) -> Decimal:
    """Сумма к оплате по начислению с учётом корректировок."""
    adjust = accrual.adjustments.aggregate(s=Sum("amount"))["s"] or Decimal(0)
    return (accrual.amount + adjust).quantize(Decimal("0.01"))


def _kopecks(amount: Decimal) -> str:
    return str(int((amount * 100).quantize(Decimal(1))))


def candidates(subsystem, *, due_from: date | None = None, due_to: date | None = None):
    qs = PropertyAccrual.objects.filter(
        contract__subsystem=subsystem, kind__in=CHARGE_KINDS, amount__gt=0,
    ).filter(Q(gis_gmp_status="") | Q(gis_gmp_status="rejected"))
    if due_from:
        qs = qs.filter(due_date__gte=due_from)
    if due_to:
        qs = qs.filter(due_date__lte=due_to)
    return qs.select_related("contract__tenant", "obligation").order_by("due_date", "pk")


def needs_clarify(subsystem):
    """Принятые начисления, сумма которых изменилась после передачи (корректировки, решение суда)."""
    qs = PropertyAccrual.objects.filter(contract__subsystem=subsystem, gis_gmp_status__in=("accepted", "partial"),
                                        gis_gmp_amount__isnull=False)
    return [a for a in qs.select_related("contract__tenant") if charge_amount(a) != a.gis_gmp_amount]


def _charge(accrual: PropertyAccrual, cfg, pay, change: str = "", reason: str = "") -> etree._Element:
    contract = accrual.contract
    tenant = contract.tenant
    kbk = accrual.obligation.kbk or cfg.gisgmp_kbk
    oktmo = accrual.obligation.oktmo or pay.default_oktmo
    if not kbk or not oktmo:
        raise GisGmpError(f"Договор № {contract.number}: в обязательстве и настройках не указаны КБК или ОКТМО")
    if not (pay.payee_inn and pay.payee_kpp and pay.treasury_account and pay.bik):
        raise GisGmpError("В настройках расчётов не заполнены реквизиты получателя (ИНН, КПП, казначейский счёт, БИК)")
    amount = charge_amount(accrual)
    if amount <= 0 and change != "cancel":
        raise GisGmpError(f"{accrual_label(accrual)}: сумма к оплате с учётом корректировок не больше нуля")
    el = etree.Element(_g("ImportedCharge"), Id=f"I_{accrual.uin}", supplierBillID=accrual.uin,
                       billDate=(accrual.posted_on or accrual.period_from).isoformat(), totalAmount=_kopecks(amount),
                       purpose=purpose(accrual)[:210], kbk=kbk, oktmo=oktmo, deliveryDate=accrual.due_date.isoformat())
    payee = etree.SubElement(el, _g("Payee"), name=pay.payee_name[:160], inn=pay.payee_inn, kpp=pay.payee_kpp)
    account = etree.SubElement(payee, _g("OrgAccount"), accountNumber=pay.treasury_account)
    etree.SubElement(account, _g("Bank"), bik=pay.bik, correspondentBankAccount=pay.corr_account)
    etree.SubElement(el, _g("Payer"), payerIdentifier=payer_identifier(tenant), payerName=tenant.name[:160])
    etree.SubElement(el, _g("BudgetIndex"), status="0", paytReason="0", taxPeriod="0", taxDocNumber="0", taxDocDate="0")
    if change:
        status = etree.SubElement(el, _g("ChangeStatus"), meaning=CHANGE[change])
        etree.SubElement(status, _g("Reason")).text = reason or ("Изменение суммы начисления" if change == "clarify"
                                                                 else "Начисление выставлено ошибочно")
    return el


def accrual_label(accrual: PropertyAccrual) -> str:
    return f"{accrual.get_kind_display()} по договору № {accrual.contract.number} за {accrual.period_from:%m.%Y}"


def purpose(accrual: PropertyAccrual) -> str:
    c = accrual.contract
    return (f"{accrual.get_kind_display()} по договору № {c.number} от {c.signed_at:%d.%m.%Y} "
            f"за период {accrual.period_from:%d.%m.%Y}–{accrual.period_to:%d.%m.%Y}")


def _package(subsystem, cfg, charges: list[etree._Element]) -> etree._Element:
    root = etree.Element(_g("ImportChargesRequest"), nsmap={"gmp": NS}, Id=f"G_{timezone.now():%Y%m%d%H%M%S%f}",
                         timestamp=timezone.now().isoformat(timespec="seconds"), senderIdentifier=cfg.urn,
                         senderRole="1")
    package = etree.SubElement(root, _g("ChargesPackage"))
    for el in charges:
        package.append(el)
    return root


def send_charges(subsystem, accruals, *, user=None, change: str = "", reason: str = "") -> dict:
    """Передаёт начисления пакетами по 100; ошибки реквизитов — в «пропущено», без отправки."""
    cfg = settings_for(subsystem)
    pay = property_payments.settings_for(subsystem)
    urn_digits(cfg.urn)
    result = {"exchanges": [], "skipped": [], "sent": 0}
    ready: list[tuple[PropertyAccrual, etree._Element]] = []
    for accrual in accruals:
        if change and accrual.gis_gmp_status not in ("accepted", "partial", "paid"):
            result["skipped"].append(f"{accrual_label(accrual)}: начисление не принято ГИС ГМП")
            continue
        if not accrual.uin:
            accrual.uin = make_uin(cfg.urn, accrual.pk)
            accrual.save(update_fields=["uin"])
        try:
            ready.append((accrual, _charge(accrual, cfg, pay, change, reason)))
        except GisGmpError as exc:
            result["skipped"].append(str(exc))
    for start in range(0, len(ready), PACKAGE):
        chunk = ready[start:start + PACKAGE]
        batch = [a for a, _ in chunk]
        ids = [a.pk for a in batch]
        if not change:
            PropertyAccrual.objects.filter(pk__in=ids).update(gis_gmp_status="sent")
        label = {"": "передача", "clarify": "уточнение", "cancel": "аннулирование"}[change]
        exchange = send_and_poll(subsystem, PropertyExchange.Service.GISGMP_CHARGES,
                                 _package(subsystem, cfg, [el for _, el in chunk]),
                                 key=f"{label}: {len(batch)}", author=user, accruals=batch)
        if exchange.status == PropertyExchange.Status.ERROR and not change:
            PropertyAccrual.objects.filter(pk__in=ids, gis_gmp_status="sent").update(gis_gmp_status="")
        result["exchanges"].append(exchange)
        result["sent"] += len(batch)
    counts: dict[str, int] = {}
    for line in result["skipped"]:
        counts[line] = counts.get(line, 0) + 1
    result["skipped"] = [f"{line} (начислений: {n})" if n > 1 else line for line, n in counts.items()]
    return result


def handle_charges_reply(exchange: PropertyExchange, reply: Reply) -> None:
    if local(reply.content) == "error":
        exchange.status = PropertyExchange.Status.REJECTED
        exchange.error = text(reply.content, "message") or "ГИС ГМП отклонила пакет"
        exchange.accruals.update(gis_gmp_status="rejected")
        return
    request_root = etree.fromstring(exchange.request_xml.encode("utf-8"),
                                    etree.XMLParser(resolve_entities=False, no_network=True))
    sent = {}
    for el in request_root.iter(_g("ImportedCharge")):
        change = el.find(_g("ChangeStatus"))
        sent[el.get("Id")] = (el.get("supplierBillID"), Decimal(el.get("totalAmount")) / 100,
                              change.get("meaning") if change is not None else "")
    by_uin = {a.uin: a for a in exchange.accruals.all()}
    accepted, rejected = 0, []
    for proto in findall(reply.content, "ImportProtocol"):
        entity = proto.get("entityID") or ""
        if entity not in sent:
            continue
        uin, amount, meaning = sent[entity]
        accrual = by_uin.get(uin)
        if accrual is None:
            continue
        if (proto.get("code") or "") == "0":
            accepted += 1
            if meaning == CHANGE["cancel"]:
                accrual.gis_gmp_status = "cancelled"
            else:
                accrual.gis_gmp_status = "accepted" if accrual.gis_gmp_status in ("sent", "", "rejected") \
                    else accrual.gis_gmp_status
                accrual.gis_gmp_amount = amount
                if accrual.gis_gmp_status in ("paid", "partial"):
                    _settle(accrual)
        else:
            rejected.append({"uin": uin, "code": proto.get("code"), "description": proto.get("description") or ""})
            if not meaning:
                accrual.gis_gmp_status = "rejected"
            elif accrual.gis_gmp_status == "sent":
                accrual.gis_gmp_status = "accepted"
        accrual.save(update_fields=["gis_gmp_status", "gis_gmp_amount"])
    exchange.accruals.filter(gis_gmp_status="sent").update(gis_gmp_status="rejected")
    exchange.result = {**exchange.result, "accepted": accepted, "rejected": rejected}
    exchange.status = PropertyExchange.Status.APPLIED
    exchange.applied_at = timezone.now()
    if rejected:
        exchange.error = f"Отклонено начислений: {len(rejected)}"


# --- платежи и квитирование ------------------------------------------------------------------------

def request_payments(subsystem, start: date, end: date, *, user=None) -> PropertyExchange:
    if start > end:
        raise GisGmpError("Начало периода позже окончания")
    cfg = settings_for(subsystem)
    urn_digits(cfg.urn)
    root = etree.Element(_g("ExportPaymentsRequest"), nsmap={"gmp": NS}, Id=f"E_{timezone.now():%Y%m%d%H%M%S%f}",
                         timestamp=timezone.now().isoformat(timespec="seconds"), senderIdentifier=cfg.urn,
                         senderRole="1")
    cond = etree.SubElement(root, _g("PaymentsExportConditions"), kind="PAYMENT")
    interval = etree.SubElement(etree.SubElement(cond, _g("TimeConditions")), _g("TimeInterval"))
    interval.set("startDate", start.isoformat())
    interval.set("endDate", end.isoformat())
    etree.SubElement(cond, _g("Payee"), inn=property_payments.settings_for(subsystem).payee_inn)
    return send_and_poll(subsystem, PropertyExchange.Service.GISGMP_PAYMENTS, root,
                         key=f"{start:%d.%m.%Y}–{end:%d.%m.%Y}", author=user)


def parse_payments(content) -> list[dict]:
    rows = []
    for info in findall(content, "PaymentInfo"):
        payer = find(info, "Payer")
        acc = find(info, "AccDoc")
        identifier = payer.get("payerIdentifier", "") if payer is not None else ""
        inn, kpp = payer_inn(identifier)
        uin = info.get("supplierBillID") or ""
        rows.append({
            "payment_id": info.get("paymentId") or "",
            "uin": "" if uin in ("", "0") else uin,
            "date": date.fromisoformat(info.get("paymentDate")[:10]),
            "amount": (Decimal(info.get("amount") or "0") / 100).quantize(Decimal("0.01")),
            "purpose": info.get("purpose") or "",
            "kbk": info.get("kbk") or "",
            "oktmo": info.get("oktmo") or "",
            "payer_name": payer.get("payerName", "") if payer is not None else "",
            "payer_inn": inn,
            "payer_kpp": kpp,
            "doc_number": acc.get("accDocNo", "") if acc is not None else "",
            "doc_date": date.fromisoformat(acc.get("accDocDate")[:10]) if acc is not None and acc.get("accDocDate") else None,
        })
    return rows


def _settle(accrual: PropertyAccrual) -> None:
    if accrual.gis_gmp_status not in ("accepted", "partial", "paid"):
        return
    paid = Payment.objects.filter(subsystem=accrual.contract.subsystem, uin=accrual.uin).exclude(
        status=Payment.Status.REFUNDED).aggregate(s=Sum("amount"))["s"] or Decimal(0)
    target = accrual.gis_gmp_amount if accrual.gis_gmp_amount is not None else charge_amount(accrual)
    if paid <= 0:
        return
    accrual.gis_gmp_status = "paid" if paid >= target else "partial"


def handle_payments_reply(exchange: PropertyExchange, reply: Reply) -> None:
    if local(reply.content) == "error":
        exchange.status = PropertyExchange.Status.REJECTED
        exchange.error = text(reply.content, "message") or "ГИС ГМП не предоставила платежи"
        return
    subsystem = exchange.subsystem
    rows = parse_payments(reply.content)
    if not rows:
        exchange.result = {"received": 0, "created": 0, "known": 0, "allocated": 0, "settled": 0, "unknown_uin": []}
        exchange.status = PropertyExchange.Status.APPLIED
        exchange.applied_at = timezone.now()
        return
    batch = PaymentImport.objects.create(subsystem=subsystem, file_format=PaymentImport.Format.GISGMP,
                                         file_name=f"ГИС ГМП, платежи за {exchange.key}", author=exchange.author)
    known, created, allocated, protocol, uins, dates = 0, 0, 0, [], set(), []
    for row in rows:
        batch.total += 1
        existing = Payment.objects.filter(subsystem=subsystem, amount=row["amount"], payer_inn=row["payer_inn"],
                                          doc_number=row["doc_number"], doc_date=row["doc_date"]).first()
        if existing is not None and row["doc_number"]:
            known += 1
            if not existing.uin and row["uin"]:
                existing.uin = row["uin"]
                existing.save(update_fields=["uin"])
        else:
            try:
                payment, is_new = property_payments.create_payment(subsystem, row, source=batch, user=exchange.author)
            except property_payments.PaymentError as exc:
                protocol.append(f"{row['payment_id']}: {exc}")
                continue
            if not is_new:
                known += 1
            else:
                created += 1
                batch.amount += payment.amount
                dates.append(payment.date)
                if property_payments.auto_allocate(payment, user=exchange.author):
                    allocated += 1
                else:
                    protocol.append(f"{payment}: в очередь ручной разноски — {payment.match_rule}")
        if row["uin"]:
            uins.add(row["uin"])
    batch.created, batch.duplicates, batch.allocated = created, known, allocated
    if dates:
        batch.period_from, batch.period_to = min(dates), max(dates)
    batch.protocol = "\n".join(protocol)
    batch.save()
    settled, unknown = 0, []
    for uin in sorted(uins):
        accrual = PropertyAccrual.objects.filter(contract__subsystem=subsystem, uin=uin).select_related("contract").first()
        if accrual is None:
            unknown.append(uin)
            continue
        _settle(accrual)
        accrual.save(update_fields=["gis_gmp_status"])
        settled += 1
    exchange.result = {"received": len(rows), "created": created, "known": known, "allocated": allocated,
                       "settled": settled, "unknown_uin": unknown, "import": batch.pk}
    exchange.status = PropertyExchange.Status.APPLIED
    exchange.applied_at = timezone.now()


def status_counts(subsystem) -> dict:
    qs = PropertyAccrual.objects.filter(contract__subsystem=subsystem, kind__in=CHARGE_KINDS, amount__gt=0)
    return dict(qs.values_list("gis_gmp_status").annotate(n=Count("pk")).values_list("gis_gmp_status", "n"))

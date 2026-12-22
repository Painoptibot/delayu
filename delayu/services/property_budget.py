"""P18. Бюджетный учёт администратора доходов и имущества казны (Инструкции 157н, 162н).

Проводки формируются из начислений, разносок поступлений и движения имущества казны; повторное формирование
за тот же период не дублирует их. Корреспонденции счетов — типовые, сверяются с учётной политикой департамента.
Выгрузка в 1С — бухгалтерская справка (ф. 0504833) в XML; уточнения КБК/ОКТМО — уведомления ф. 0531852 для
казначейства (эмулятор ТФФ до подключения СУФД).
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal
from xml.etree import ElementTree as ET

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from delayu.models import DocumentFile
from delayu.models_property import PropertyObject, PropertyValue
from delayu.models_property_budget import BudgetExport, BudgetPosting
from delayu.models_property_contracts import FinancialObligation, PropertyAccrual
from delayu.models_property_payments import PaymentAllocation, PaymentClarification
from delayu.services import property_casework as cw

P = BudgetPosting
Op = P.Operation
OK = FinancialObligation.Kind
RECEIPTS = "1 210 02 000"
# вид платы → (счёт расчётов без кода операции, доход)
INCOME = {
    OK.RENT: ("1 205 21", "1 401 10 121"),
    OK.SERVITUDE: ("1 205 21", "1 401 10 121"),
    OK.NTO: ("1 205 21", "1 401 10 121"),
    OK.SALE: ("1 205 71", "1 401 10 172"),
    OK.UNJUST: ("1 205 89", "1 401 10 189"),
    OK.COURT: ("1 209 34", "1 401 10 134"),
}
PENALTY = ("1 209 45", "1 401 10 145")
TREASURY = {
    PropertyObject.Kind.LAND: "1 108 55",
    PropertyObject.Kind.MOVABLE: "1 108 52",
}
TREASURY_DEFAULT = "1 108 51"
TREASURY_IN_CREDIT = "1 401 10 195"
TREASURY_OUT_DEBIT = "1 401 10 172"


class BudgetError(cw.CaseError):
    pass


def _put(subsystem, source, source_id, operation, **fields) -> bool:
    _, created = P.objects.get_or_create(subsystem=subsystem, source=source, source_id=source_id, operation=operation,
                                         defaults=fields)
    return created


def _balance_value(obj: PropertyObject, day: date) -> Decimal | None:
    value = (PropertyValue.objects.filter(object=obj, kind=PropertyValue.Kind.BALANCE, date__lte=day)
             .order_by("-date", "-pk").first())
    return value.amount if value else None


@transaction.atomic
def build(subsystem, start: date, end: date) -> dict:
    if end < start:
        raise BudgetError("Дата окончания раньше начала периода")
    created = defaultdict(int)
    accruals = (PropertyAccrual.objects.filter(contract__subsystem=subsystem)
                .select_related("obligation", "contract", "contract__tenant"))
    for a in accruals:
        day = a.posted_on or a.due_date
        if not (start <= day <= end) or not a.amount:
            continue
        ob = a.obligation
        if a.kind in PropertyAccrual.PENALTY_KINDS:
            settle, income = PENALTY
            op = Op.PENALTY
        else:
            settle, income = INCOME.get(ob.kind, INCOME[OK.RENT])
            op = Op.ACCRUAL
        debit, credit = f"{settle} 560", income
        if a.amount < 0:
            debit, credit = credit, debit
        text = f"{a.get_kind_display()} за {a.period_from:%m.%Y}, договор {a.contract.number}, {a.contract.tenant.name}"
        if _put(subsystem, "accrual", a.pk, op, date=day, debit=debit, credit=credit, amount=abs(a.amount), kbk=ob.kbk,
                contract=a.contract, description=text[:512]):
            created[op] += 1

    allocations = (PaymentAllocation.objects.filter(contract__subsystem=subsystem, cancelled_at__isnull=True,
                                                    posted_on__gte=start, posted_on__lte=end)
                   .select_related("payment", "obligation", "contract"))
    for al in allocations:
        if al.kind == PaymentAllocation.Kind.PENALTY:
            settle, op = PENALTY[0], Op.RECEIPT_PENALTY
        else:
            settle, op = INCOME.get(al.obligation.kind, INCOME[OK.RENT])[0], Op.RECEIPT
        p = al.payment
        text = f"Поступление п/п № {p.doc_number or '—'} от {p.date:%d.%m.%Y}, договор {al.contract.number}"
        if _put(subsystem, "allocation", al.pk, op, date=al.posted_on, debit=RECEIPTS, credit=f"{settle} 660",
                amount=al.amount, kbk=al.obligation.kbk or p.kbk, contract=al.contract, description=text[:512]):
            created[op] += 1

    objects = PropertyObject.objects.filter(subsystem=subsystem, in_treasury=True)
    for obj in objects.filter(included_at__gte=start, included_at__lte=end):
        amount = _balance_value(obj, end)
        if amount and _put(subsystem, "object", obj.pk, Op.TREASURY_IN, date=obj.included_at,
                           debit=f"{TREASURY.get(obj.kind, TREASURY_DEFAULT)} 310", credit=TREASURY_IN_CREDIT,
                           amount=amount, object=obj, description=f"Принят в казну: {obj.reg_number} {obj.name}"[:512]):
            created[Op.TREASURY_IN] += 1
    for obj in objects.filter(excluded_at__gte=start, excluded_at__lte=end):
        amount = _balance_value(obj, obj.excluded_at)
        if amount and _put(subsystem, "object", obj.pk, Op.TREASURY_OUT, date=obj.excluded_at, debit=TREASURY_OUT_DEBIT,
                           credit=f"{TREASURY.get(obj.kind, TREASURY_DEFAULT)} 410", amount=amount, object=obj,
                           description=f"Выбыл из казны: {obj.reg_number} {obj.name}"[:512]):
            created[Op.TREASURY_OUT] += 1
    return {"total": sum(created.values()), "by_operation": {Op(k).label: v for k, v in created.items()}}


def postings(subsystem, start: date, end: date):
    return P.objects.filter(subsystem=subsystem, date__gte=start, date__lte=end).select_related("contract", "object", "export")


def turnover(subsystem, start: date, end: date) -> list[dict]:
    """Обороты по счетам за период: дебет и кредит."""
    rows: dict[str, dict] = {}
    for p in P.objects.filter(subsystem=subsystem, date__gte=start, date__lte=end).values("debit", "credit", "amount"):
        rows.setdefault(p["debit"], {"account": p["debit"], "debit": Decimal(0), "credit": Decimal(0)})["debit"] += p["amount"]
        rows.setdefault(p["credit"], {"account": p["credit"], "debit": Decimal(0), "credit": Decimal(0)})["credit"] += p["amount"]
    return [rows[k] for k in sorted(rows)]


def _save(subsystem, kind, start, end, content: bytes, filename: str, user, count: int, total: Decimal) -> BudgetExport:
    number = cw.next_number(subsystem, f"budget-{kind}", "БУ" if kind == BudgetExport.Kind.ONEC else "УВ", end.year)
    document = DocumentFile(subsystem=subsystem, title=f"{BudgetExport.Kind(kind).label} № {number}",
                            doc_type=DocumentFile.DocType.OTHER,
                            uploaded_by=cw.author_or_admin(subsystem, user))
    document.file.save(filename, ContentFile(content), save=False)
    document.save()
    return BudgetExport.objects.create(subsystem=subsystem, kind=kind, number=number, period_from=start, period_to=end,
                                       count=count, total=total, document=document, author=user)


def _xml(root: ET.Element) -> bytes:
    buf = io.BytesIO()
    ET.ElementTree(root).write(buf, encoding="utf-8", xml_declaration=True)
    return buf.getvalue()


@transaction.atomic
def export_1c(subsystem, start: date, end: date, *, user=None) -> BudgetExport:
    pending = list(postings(subsystem, start, end).filter(export__isnull=True))
    if not pending:
        raise BudgetError("Нет новых проводок за период — сформируйте проводки")
    root = ET.Element("БухгалтерскаяСправка", {"Форма": "0504833", "Организация": subsystem.name,
                                               "ПериодС": f"{start:%Y-%m-%d}", "ПериодПо": f"{end:%Y-%m-%d}"})
    for p in pending:
        ET.SubElement(root, "Проводка", {
            "Дата": f"{p.date:%Y-%m-%d}", "Дебет": p.debit, "Кредит": p.credit, "Сумма": f"{p.amount:.2f}",
            "КБК": p.kbk, "Операция": p.get_operation_display(), "Содержание": p.description,
            "Договор": p.contract.number if p.contract_id else "", "Объект": p.object.reg_number if p.object_id else "",
        })
    total = sum((p.amount for p in pending), Decimal(0))
    export = _save(subsystem, BudgetExport.Kind.ONEC, start, end, _xml(root), f"spravka_0504833_{end:%Y%m%d}.xml", user,
                   len(pending), total)
    P.objects.filter(pk__in=[p.pk for p in pending]).update(export=export)
    return export


def clarifications(subsystem, start: date, end: date):
    qs = (PaymentClarification.objects.filter(payment__subsystem=subsystem, date__gte=start, date__lte=end)
          .select_related("payment").order_by("date", "pk"))
    return [c for c in qs if any(c.old_values.get(k) != c.new_values.get(k) for k in ("kbk", "oktmo"))]


@transaction.atomic
def export_uuvp(subsystem, start: date, end: date, *, user=None) -> BudgetExport:
    items = clarifications(subsystem, start, end)
    if not items:
        raise BudgetError("Уточнений КБК или ОКТМО за период нет")
    root = ET.Element("УведомленияОбУточнении", {"Форма": "0531852", "Администратор": subsystem.name,
                                                  "ПериодС": f"{start:%Y-%m-%d}", "ПериодПо": f"{end:%Y-%m-%d}"})
    for c in items:
        p = c.payment
        node = ET.SubElement(root, "Уведомление", {"Номер": c.number, "Дата": f"{c.date:%Y-%m-%d}", "Основание": c.reason})
        ET.SubElement(node, "Платёж", {"Номер": p.doc_number, "Дата": f"{(p.doc_date or p.date):%Y-%m-%d}",
                                       "Сумма": f"{p.amount:.2f}", "Плательщик": p.payer_name, "ИНН": p.payer_inn})
        ET.SubElement(node, "Было", {"КБК": c.old_values.get("kbk") or "", "ОКТМО": c.old_values.get("oktmo") or ""})
        ET.SubElement(node, "Стало", {"КБК": c.new_values.get("kbk") or "", "ОКТМО": c.new_values.get("oktmo") or ""})
    total = sum((c.payment.amount for c in items), Decimal(0))
    return _save(subsystem, BudgetExport.Kind.UUVP, start, end, _xml(root), f"uuvp_0531852_{end:%Y%m%d}.xml", user,
                 len(items), total)


def postings_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Проводки"
    ws.append(["Дата", "Операция", "Дебет", "Кредит", "Сумма", "КБК", "Договор", "Объект", "Содержание", "Выгрузка"])
    for p in queryset:
        ws.append([p.date, p.get_operation_display(), p.debit, p.credit, p.amount, p.kbk,
                   p.contract.number if p.contract_id else "", p.object.reg_number if p.object_id else "", p.description,
                   p.export.number if p.export_id else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def last_built(subsystem):
    return P.objects.filter(subsystem=subsystem).aggregate(last=Max("created_at"))["last"]


def default_period() -> tuple[date, date]:
    today = timezone.localdate()
    return date(today.year, today.month, 1), today

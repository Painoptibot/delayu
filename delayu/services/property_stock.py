"""P21. Складской учёт: склады, номенклатура, проведение документов и остатки.

Поступление увеличивает остаток. Отпуск и списание уменьшают его и не проводят остаток в минус.
Перемещение уменьшает склад-источник и увеличивает склад-получатель.
Инвентаризация приводит остаток к пересчитанному количеству: излишек приходуется, недостача списывается.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from delayu.models_property_stock import (
    PropertyStockDocument,
    PropertyStockItem,
    PropertyStockLine,
    PropertyWarehouse,
)
from delayu.services import property_casework as cw

QTY = Decimal("0.001")
MONEY = Decimal("0.01")
OUTGOING = (
    PropertyStockDocument.Kind.ISSUE,
    PropertyStockDocument.Kind.WRITEOFF,
    PropertyStockDocument.Kind.TRANSFER,
)


class StockError(cw.CaseError):
    pass


def _qty(value) -> Decimal:
    return Decimal(value).quantize(QTY, rounding=ROUND_HALF_UP)


def _money(value) -> Decimal:
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def open_warehouse(subsystem, *, code: str, name: str, kind: str, address: str = "", holder=None) -> PropertyWarehouse:
    code = (code or "").strip()
    name = (name or "").strip()
    if not code or not name:
        raise StockError("У склада нужны код и наименование.")
    if kind not in PropertyWarehouse.Kind.values:
        raise StockError("Неизвестный вид склада.")
    if kind == PropertyWarehouse.Kind.HOLDER and holder is None:
        raise StockError("Для склада балансодержателя укажите учреждение.")
    if kind == PropertyWarehouse.Kind.TREASURY:
        holder = None
    if PropertyWarehouse.objects.filter(subsystem=subsystem, code=code).exists():
        raise StockError(f"Склад с кодом «{code}» уже есть.")
    return PropertyWarehouse.objects.create(
        subsystem=subsystem, code=code, name=name, kind=kind, address=(address or "").strip(), holder=holder,
    )


def open_item(subsystem, *, code: str, name: str, unit: str = "шт", category: str = "") -> PropertyStockItem:
    code = (code or "").strip()
    name = (name or "").strip()
    unit = (unit or "").strip() or "шт"
    category = category or PropertyStockItem.Category.MATERIAL
    if not code or not name:
        raise StockError("У номенклатуры нужны код и наименование.")
    if category not in PropertyStockItem.Category.values:
        raise StockError("Неизвестная категория номенклатуры.")
    if PropertyStockItem.objects.filter(subsystem=subsystem, code=code).exists():
        raise StockError(f"Номенклатура с кодом «{code}» уже есть.")
    return PropertyStockItem.objects.create(
        subsystem=subsystem, code=code, name=name, unit=unit, category=category,
    )


def draft(subsystem, *, kind: str, day: date, warehouse: PropertyWarehouse, warehouse_to=None,
          basis: str = "", note: str = "", user=None) -> PropertyStockDocument:
    if kind not in PropertyStockDocument.Kind.values:
        raise StockError("Неизвестный вид документа.")
    _active(warehouse)
    if warehouse.subsystem_id != subsystem.pk:
        raise StockError("Склад относится к другому контуру.")
    if kind == PropertyStockDocument.Kind.TRANSFER:
        if warehouse_to is None:
            raise StockError("Для перемещения укажите склад-получатель.")
        _active(warehouse_to)
        if warehouse_to.pk == warehouse.pk:
            raise StockError("Склад-получатель должен отличаться от склада-источника.")
        if warehouse_to.subsystem_id != subsystem.pk:
            raise StockError("Склад-получатель относится к другому контуру.")
    elif warehouse_to is not None:
        raise StockError("Склад-получатель указывается только в перемещении.")
    number = cw.next_number(subsystem, "stock", "СК", day.year)
    return PropertyStockDocument.objects.create(
        subsystem=subsystem, number=number, kind=kind, date=day, warehouse=warehouse, warehouse_to=warehouse_to,
        basis=(basis or "").strip(), note=(note or "").strip(), created_by=user if getattr(user, "is_authenticated", False) else None,
    )


def add_line(document: PropertyStockDocument, item: PropertyStockItem, qty, price=0) -> PropertyStockLine:
    _editable(document)
    if item.subsystem_id != document.subsystem_id or not item.is_active:
        raise StockError("Номенклатура недоступна в этом контуре.")
    quantity = _qty(qty)
    if document.kind == PropertyStockDocument.Kind.INVENTORY:
        if quantity < 0:
            raise StockError("Пересчитанный остаток не может быть отрицательным.")
    elif quantity <= 0:
        raise StockError("Количество должно быть больше нуля.")
    cost = _money(price or 0)
    if cost < 0:
        raise StockError("Цена не может быть отрицательной.")
    if PropertyStockLine.objects.filter(document=document, item=item).exists():
        raise StockError(f"«{item.name}» уже есть в документе.")
    return PropertyStockLine.objects.create(document=document, item=item, qty=quantity, price=cost)


def remove_line(document: PropertyStockDocument, line: PropertyStockLine) -> None:
    _editable(document)
    if line.document_id != document.pk:
        raise StockError("Строка относится к другому документу.")
    line.delete()


def delete_draft(document: PropertyStockDocument) -> None:
    _editable(document)
    document.delete()


@transaction.atomic
def post(document: PropertyStockDocument, user=None) -> PropertyStockDocument:
    document = PropertyStockDocument.objects.select_for_update().get(pk=document.pk)
    _editable(document)
    lines = list(document.lines.select_related("item").order_by("pk"))
    if not lines:
        raise StockError("В документе нет строк.")
    warehouse_ids = [document.warehouse_id]
    if document.warehouse_to_id:
        warehouse_ids.append(document.warehouse_to_id)
    list(PropertyWarehouse.objects.select_for_update().filter(pk__in=warehouse_ids))
    later = PropertyStockDocument.objects.filter(
        subsystem_id=document.subsystem_id, status=PropertyStockDocument.Status.POSTED,
    ).filter(Q(warehouse_id__in=warehouse_ids) | Q(warehouse_to_id__in=warehouse_ids)).filter(
        Q(date__gt=document.date) | Q(date=document.date, pk__gt=document.pk),
    )
    if later.exists():
        raise StockError("По этому складу уже есть более поздний проведённый документ. Новый документ должен быть следующей датой.")
    _active(document.warehouse)
    if document.warehouse_to_id:
        _active(document.warehouse_to)
    stored = _effects(document.subsystem, day=document.date, before_document=document)
    running = {key: qty for key, (qty, _amount) in stored.items()}
    for line in lines:
        key = (document.warehouse_id, line.item_id)
        have = running.get(key, Decimal(0))
        if document.kind == PropertyStockDocument.Kind.INVENTORY:
            delta = _qty(line.qty - have)
            if delta == 0:
                raise StockError(f"Остаток «{line.item.name}» уже равен пересчёту ({_plain(have)}).")
            line.movement = delta
        elif document.kind in OUTGOING:
            if have < line.qty:
                raise StockError(
                    f"Недостаточно «{line.item.name}» на складе «{document.warehouse}»: "
                    f"есть {_plain(have)} {line.item.unit}, в документе {_plain(line.qty)}."
                )
            line.movement = _qty(-line.qty)
        else:
            line.movement = line.qty
        line.amount = _money(line.movement * line.price)
        line.save(update_fields=["movement", "amount"])
        running[key] = have + line.movement
        if document.kind == PropertyStockDocument.Kind.TRANSFER:
            dest = (document.warehouse_to_id, line.item_id)
            running[dest] = running.get(dest, Decimal(0)) - line.movement
    document.status = PropertyStockDocument.Status.POSTED
    document.posted_at = timezone.now()
    document.posted_by = user if getattr(user, "is_authenticated", False) else None
    document.save(update_fields=["status", "posted_at", "posted_by"])
    return document


def balance_rows(subsystem, *, warehouse_id=None, day: date | None = None) -> list[dict]:
    """Остатки с ненулевым количеством или суммой. Сумма — по ценам проведённых документов."""
    effects = _effects(subsystem, day=day, warehouse_id=warehouse_id)
    if not effects:
        return []
    warehouses = {w.pk: w for w in PropertyWarehouse.objects.filter(pk__in={wid for wid, _ in effects})}
    items = {i.pk: i for i in PropertyStockItem.objects.filter(pk__in={iid for _, iid in effects})}
    rows = []
    for (wid, iid), (quantity, amount) in effects.items():
        if quantity == 0 and amount == 0:
            continue
        item = items[iid]
        rows.append({
            "warehouse": warehouses[wid],
            "item": item,
            "qty": quantity,
            "amount": amount,
            "unit": item.unit,
        })
    rows.sort(key=lambda row: (row["warehouse"].name, row["item"].name))
    return rows


def balances_xlsx(rows) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Остатки"
    ws.append(["Склад", "Код", "Номенклатура", "Категория", "Количество", "Единица", "Сумма"])
    for row in rows:
        ws.append([
            row["warehouse"].name, row["item"].code, row["item"].name, row["item"].get_category_display(),
            row["qty"], row["unit"], row["amount"],
        ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def summary(subsystem) -> dict:
    posted = PropertyStockDocument.objects.filter(subsystem=subsystem, status=PropertyStockDocument.Status.POSTED)
    return {
        "warehouses": PropertyWarehouse.objects.filter(subsystem=subsystem, is_active=True).count(),
        "items": PropertyStockItem.objects.filter(subsystem=subsystem, is_active=True).count(),
        "drafts": PropertyStockDocument.objects.filter(subsystem=subsystem, status=PropertyStockDocument.Status.DRAFT).count(),
        "posted": posted.count(),
    }


def _editable(document: PropertyStockDocument) -> None:
    document.refresh_from_db(fields=["status"])
    if document.status != PropertyStockDocument.Status.DRAFT:
        raise StockError("Проведённый документ не изменяется.")


def _active(warehouse: PropertyWarehouse) -> None:
    if not warehouse.is_active:
        raise StockError(f"Склад «{warehouse}» закрыт.")


def _effects(subsystem, *, day: date | None = None, warehouse_id=None, before_document=None) -> dict:
    """(склад, номенклатура) → (количество, сумма) по проведённым документам."""
    qs = PropertyStockLine.objects.filter(
        document__subsystem=subsystem, document__status=PropertyStockDocument.Status.POSTED,
    ).select_related("document")
    if day is not None:
        cond = Q(document__date__lt=day)
        if before_document is not None:
            cond |= Q(document__date=day, document__pk__lt=before_document.pk)
        else:
            cond |= Q(document__date=day)
        qs = qs.filter(cond)
    totals: dict[tuple[int, int], list] = {}

    def add(wid, iid, quantity, amount):
        bucket = totals.setdefault((wid, iid), [Decimal(0), Decimal(0)])
        bucket[0] += quantity
        bucket[1] += amount

    for line in qs:
        if line.movement is None:
            continue
        doc = line.document
        if warehouse_id not in (None, doc.warehouse_id, doc.warehouse_to_id):
            continue
        if warehouse_id in (None, doc.warehouse_id):
            add(doc.warehouse_id, line.item_id, line.movement, line.amount)
        if doc.kind == PropertyStockDocument.Kind.TRANSFER and doc.warehouse_to_id and warehouse_id in (None, doc.warehouse_to_id):
            add(doc.warehouse_to_id, line.item_id, -line.movement, -line.amount)
    return {key: (_qty(qty), _money(amount)) for key, (qty, amount) in totals.items()}


def _plain(value: Decimal) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text or "0"

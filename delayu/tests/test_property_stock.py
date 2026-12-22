from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import PropertyStockDocument, PropertyStockItem, PropertyWarehouse, Subsystem
from delayu.services import property_stock as stock
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def _pair(demo):
    warehouse = stock.open_warehouse(demo, code="TEST", name="Тестовый склад", kind="treasury")
    item = stock.open_item(demo, code="LAMP", name="Лампа", unit="шт")
    return warehouse, item


def test_demo_balances(demo):
    school = PropertyWarehouse.objects.get(subsystem=demo, code="SCHOOL")
    treasury = PropertyWarehouse.objects.get(subsystem=demo, code="KAZNA")
    rows = {(row["warehouse"].code, row["item"].code): row["qty"] for row in stock.balance_rows(demo)}
    assert rows[("SCHOOL", "PAPER")] == Decimal("15.000")
    assert rows[("SCHOOL", "CHAIR")] == Decimal("12.000")
    assert rows[("KAZNA", "PAPER")] == Decimal("5.000")
    assert ("KAZNA", "CHAIR") not in rows
    assert school.holder_id and treasury.kind == PropertyWarehouse.Kind.TREASURY


def test_receipt_issue_and_shortage(demo):
    warehouse, item = _pair(demo)
    receipt = stock.draft(demo, kind="receipt", day=date(2026, 12, 1), warehouse=warehouse, basis="Накладная 1")
    stock.add_line(receipt, item, qty=Decimal("10"), price=Decimal("100"))
    stock.post(receipt)
    issue = stock.draft(demo, kind="issue", day=date(2026, 12, 2), warehouse=warehouse, basis="Требование 1")
    stock.add_line(issue, item, qty=Decimal("4"), price=Decimal("100"))
    stock.post(issue)
    over = stock.draft(demo, kind="writeoff", day=date(2026, 12, 3), warehouse=warehouse, basis="Акт")
    stock.add_line(over, item, qty=Decimal("7"), price=Decimal("100"))
    with pytest.raises(stock.StockError, match="Недостаточно"):
        stock.post(over)
    rows = stock.balance_rows(demo, warehouse_id=warehouse.pk)
    assert rows[0]["qty"] == Decimal("6.000") and rows[0]["amount"] == Decimal("600.00")
    with pytest.raises(stock.StockError, match="не изменяется"):
        stock.add_line(receipt, item, qty=1, price=0)


def test_transfer_and_inventory(demo):
    source, item = _pair(demo)
    target = stock.open_warehouse(demo, code="TEST2", name="Второй склад", kind="treasury")
    receipt = stock.draft(demo, kind="receipt", day=date(2026, 12, 1), warehouse=source)
    stock.add_line(receipt, item, qty=Decimal("8"), price=Decimal("50"))
    stock.post(receipt)
    move = stock.draft(demo, kind="transfer", day=date(2026, 12, 4), warehouse=source, warehouse_to=target)
    stock.add_line(move, item, qty=Decimal("3"), price=Decimal("50"))
    stock.post(move)
    counted = stock.draft(demo, kind="inventory", day=date(2026, 12, 5), warehouse=source, basis="Опись")
    stock.add_line(counted, item, qty=Decimal("4"), price=Decimal("50"))
    stock.post(counted)
    rows = {(row["warehouse"].code, row["item"].code): (row["qty"], row["amount"]) for row in stock.balance_rows(demo)}
    assert rows[("TEST", "LAMP")] == (Decimal("4.000"), Decimal("200.00"))
    assert rows[("TEST2", "LAMP")] == (Decimal("3.000"), Decimal("150.00"))
    with pytest.raises(stock.StockError, match="уже есть"):
        stock.open_item(demo, code="LAMP", name="Другая лампа")
    with pytest.raises(stock.StockError, match="получатель"):
        stock.draft(demo, kind="transfer", day=date(2026, 12, 6), warehouse=source, warehouse_to=source)


def test_stock_screens(demo, client):
    client.force_login(User.objects.get(username="prop_lease"))
    assert client.get(reverse("property-stock")).status_code == 403
    client.force_login(User.objects.get(username="prop_finance"))
    home = client.get(reverse("property-stock"))
    assert home.status_code == 200 and b"PAPER" in home.content
    assert client.get(reverse("property-stock-balances"), {"export": "xlsx"}).status_code == 200
    school = PropertyWarehouse.objects.get(subsystem=demo, code="SCHOOL")
    item = PropertyStockItem.objects.get(subsystem=demo, code="CHAIR")
    created = client.post(reverse("property-stock-document-create"), {
        "kind": "issue", "date": "2026-12-04", "warehouse": school.pk, "basis": "Требование 12",
    })
    document = PropertyStockDocument.objects.get(basis="Требование 12")
    assert created.status_code == 302
    url = reverse("property-stock-document", args=[document.pk])
    assert client.post(url, {"action": "add_line", "item": item.pk, "qty": "2", "price": "4200"}).status_code == 302
    assert client.post(url, {"action": "post"}).status_code == 302
    document.refresh_from_db()
    assert document.status == PropertyStockDocument.Status.POSTED
    rows = {(row["warehouse"].code, row["item"].code): row["qty"] for row in stock.balance_rows(demo)}
    assert rows[("SCHOOL", "CHAIR")] == Decimal("10.000")
    client.force_login(User.objects.get(username="prop_registry"))
    assert client.get(reverse("property-stock")).status_code == 200
    assert client.get(reverse("property-stock-document-create")).status_code == 403

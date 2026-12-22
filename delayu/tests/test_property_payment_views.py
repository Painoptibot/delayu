from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from delayu.models import Subsystem
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_payments import (
    Payment,
    PaymentImport,
    PeriodClosing,
    PropertySettings,
)
from delayu.services import property_payments as pay
from delayu.services.property_debt import contract_balance
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def test_demo_payments_seeded(demo):
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    assert lease.allocations.filter(cancelled_at__isnull=True).exists()
    balance = contract_balance(lease)
    assert Decimal(0) < balance["debt"] < balance["accrued"]
    assert pay.unallocated(demo).count() == 2
    assert PropertySettings.objects.get(subsystem=demo).payee_inn


def test_pages_render(client, demo):
    login(client, "prop_finance")
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    payment = Payment.objects.filter(subsystem=demo, contract=lease).first()
    queued = pay.unallocated(demo).first()
    urls = [
        reverse("property-payments"), reverse("property-payments") + "?status=queue&q=Петров",
        reverse("property-payment-create"), reverse("property-payment-detail", args=[payment.pk]),
        reverse("property-payment-detail", args=[queued.pk]),
        reverse("property-payment-imports"), reverse("property-refunds"), reverse("property-payment-settings"),
        reverse("property-osv"), reverse("property-osv") + "?group=property&start=2026-01-01&end=2026-06-30",
        reverse("property-debts"), reverse("property-debts") + "?group=servitude", reverse("property-closings"),
        reverse("property-contract-detail", args=[lease.pk]) + "?tab=payments",
    ]
    for url in urls:
        assert client.get(url).status_code == 200, url
    for url in (reverse("property-osv") + "?export=xlsx", reverse("property-debts") + "?export=xlsx"):
        assert client.get(url).content[:2] == b"PK", url


def test_manual_payment_allocate_and_cancel(client, demo):
    login(client, "prop_lease")
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    response = client.post(reverse("property-payment-create"), {
        "date": "2026-11-05", "amount": "1000.00", "doc_number": "555", "payer_name": "Гражданин",
        "purpose": "оплата",
    })
    payment = Payment.objects.get(subsystem=demo, doc_number="555")
    assert response.status_code == 302 and payment.status == Payment.Status.UNALLOCATED
    url = reverse("property-payment-detail", args=[payment.pk])
    client.post(url, {"action": "allocate", "contract": lease.pk, "amount": "600.00"})
    payment.refresh_from_db()
    assert payment.status == Payment.Status.PARTIAL and payment.contract == lease
    allocation = payment.allocations.get()
    client.post(url, {"action": "cancel", "allocation": allocation.pk, "reason": "ошибка"})
    allocation.refresh_from_db()
    assert allocation.cancelled_at and allocation.cancel_reason == "ошибка"
    client.post(url, {"action": "refund", "amount": "1000.00", "reason": "Ошибочный платёж"})
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED
    refund = payment.refunds.get()
    assert client.post(url, {"action": "refund_status", "refund": refund.pk, "status": "approved"}).status_code == 403


def test_statement_upload(client, demo):
    login(client, "prop_lease")
    content = ("Дата;Сумма;ИНН плательщика;Плательщик;Назначение платежа\n"
               "03.11.2026;13005,00;2310900003;ООО Демо;Аренда по договору А-17/2024\n").encode()
    response = client.post(reverse("property-payment-imports"),
                           {"file": SimpleUploadedFile("vypiska.csv", content, content_type="text/csv")})
    batch = PaymentImport.objects.get(subsystem=demo, file_name="vypiska.csv")
    assert response.status_code == 302 and batch.created == 1 and batch.allocated == 1
    again = client.post(reverse("property-payment-imports"),
                        {"file": SimpleUploadedFile("vypiska.csv", content, content_type="text/csv")}, follow=True)
    assert "уже загружен" in again.content.decode()
    assert client.get(reverse("property-payment-import-detail", args=[batch.pk])).status_code == 200


def test_closing_requires_full_access(client, demo):
    login(client, "prop_lease")
    assert client.post(reverse("property-closings"), {"action": "close", "day": "2026-06-30"}).status_code == 403
    assert client.post(reverse("property-payment-settings"), {"payee_name": "x"}).status_code == 403
    login(client, "prop_finance")
    client.post(reverse("property-closings"), {"action": "close", "day": "2026-06-30"})
    closing = PeriodClosing.objects.get(subsystem=demo)
    assert closing.closed_to == date(2026, 6, 30) and closing.balances.exists()
    response = client.post(reverse("property-closings"), {"action": "verify", "closing": closing.pk}, follow=True)
    assert "совпадает" in response.content.decode()
    client.post(reverse("property-closings"), {"action": "reopen"})
    assert not PeriodClosing.objects.filter(subsystem=demo).exists()


def test_contract_documents(client, demo):
    login(client, "prop_lease")
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    base = {"start": "2026-01-01", "end": "2026-10-31"}
    statement = client.get(reverse("property-contract-document", args=[lease.pk, "statement"]), base)
    assert statement.content[:2] == b"PK"
    act = client.get(reverse("property-contract-document", args=[lease.pk, "reconciliation"]), base)
    assert act.content[:2] == b"PK" and "wordprocessingml" in act["Content-Type"]
    receipt = client.get(reverse("property-contract-document", args=[lease.pk, "receipt"]), {"amount": "13005"})
    assert receipt.content[:4] == b"%PDF"
    assert client.get(reverse("property-contract-document", args=[lease.pk, "receipt"])).status_code == 302

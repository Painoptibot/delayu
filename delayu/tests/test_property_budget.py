from datetime import date
from xml.etree import ElementTree as ET

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import (
    BudgetExport,
    BudgetPosting,
    Payment,
    PaymentClarification,
    Subsystem,
)
from delayu.services import property_budget as bu
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
START, END = date(2020, 1, 1), date(2026, 12, 31)


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def test_build_is_idempotent_and_balanced(demo):
    result = bu.build(demo, START, END)
    assert result["total"] > 0
    ops = set(BudgetPosting.objects.filter(subsystem=demo).values_list("operation", flat=True))
    assert {"accrual", "receipt"} <= ops
    assert bu.build(demo, START, END)["total"] == 0
    rows = bu.turnover(demo, START, END)
    assert sum(r["debit"] for r in rows) == sum(r["credit"] for r in rows)
    accrual = BudgetPosting.objects.filter(subsystem=demo, operation="accrual").first()
    assert accrual.debit.endswith("560") and accrual.credit.startswith("1 401 10")
    with pytest.raises(bu.BudgetError, match="раньше"):
        bu.build(demo, END, START)


def test_exports(demo):
    bu.build(demo, START, END)
    export = bu.export_1c(demo, START, END)
    root = ET.fromstring(export.document.file.open("rb").read())
    assert root.get("Форма") == "0504833" and len(root) == export.count == BudgetPosting.objects.filter(subsystem=demo).count()
    with pytest.raises(bu.BudgetError, match="Нет новых"):
        bu.export_1c(demo, START, END)
    with pytest.raises(bu.BudgetError, match="Уточнений"):
        bu.export_uuvp(demo, date(2000, 1, 1), date(2000, 1, 2))
    payment = Payment.objects.filter(subsystem=demo).first()
    PaymentClarification.objects.create(payment=payment, number="УТ-1", date=date(2026, 11, 1), reason="Ошибка в КБК",
                                        old_values={"kbk": "00011105012040000120", "oktmo": "03701000"},
                                        new_values={"kbk": "92011105012040000120", "oktmo": "03701000"})
    uuvp = bu.export_uuvp(demo, date(2026, 11, 1), date(2026, 11, 30))
    assert uuvp.kind == BudgetExport.Kind.UUVP and uuvp.count == 1


def test_views(client, demo):
    client.force_login(User.objects.get(username="prop_finance"))
    url = reverse("property-budget")
    params = {"start": "2020-01-01", "end": "2026-12-31"}
    client.post(url, {**params, "action": "build"})
    resp = client.get(url, params)
    assert resp.status_code == 200 and resp.context["not_exported"] > 0 and resp.context["turnover"]
    assert client.get(url, {**params, "export": "xlsx"}).status_code == 200
    client.post(url, {**params, "action": "onec"})
    export = BudgetExport.objects.get(subsystem=demo)
    assert client.get(url, {"download": export.pk}).status_code == 200
    client.force_login(User.objects.get(username="prop_viewer"))
    assert client.get(url).status_code == 403

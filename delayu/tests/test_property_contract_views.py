from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import Subsystem
from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import (
    CalcMethod,
    CalcParameterValue,
    IndexationRun,
    LeaseContract,
    PropertyAccrual,
)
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


def test_demo_contracts_seeded_and_accrued(demo):
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    assert lease.status == LeaseContract.Status.ACTIVE
    first = lease.accruals.order_by("period_from").first()
    # 86,7 × 1500 × 1,2 × 1,0 / 12
    assert first.amount == Decimal("13005.00")
    assert LeaseContract.objects.filter(subsystem=demo, kind=LeaseContract.Kind.SERVITUDE).exists()


def test_pages_render(client, demo):
    login(client, "prop_lease")
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    premise = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")
    urls = [
        reverse("property-contracts"), reverse("property-contracts") + "?filter=ending&q=Демо",
        reverse("property-contract-create") + f"?object={premise.pk}",
        reverse("property-contract-edit", args=[lease.pk]),
        reverse("property-methods"), reverse("property-method-create"), reverse("property-parameters"),
        reverse("property-penalty-rules"), reverse("property-accruals"), reverse("property-indexation"),
        reverse("property-object-detail", args=[premise.pk]) + "?tab=contracts",
        reverse("property-hub"),
    ]
    urls += [reverse("property-contract-detail", args=[lease.pk]) + f"?tab={t}"
             for t in ("main", "terms", "accruals", "agreements", "links")]
    for url in urls:
        response = client.get(url)
        assert response.status_code == 200, url
    response = client.get(reverse("property-contracts") + "?export=xlsx")
    assert response["Content-Type"].startswith("application/vnd.openxmlformats")


def test_create_contract_via_form_and_agreement(client, demo):
    login(client, "prop_lease")
    method = CalcMethod.objects.get(subsystem=demo, code="rent_area_rate")
    premise = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")
    tenant = PropertySubject.objects.get(subsystem=demo, inn="2310900004")
    mo = PropertySubject.objects.get(subsystem=demo, inn="2310032246")
    data = {
        "number": "", "signed_at": "2026-01-10", "kind": "lease_treasury", "basis": "auction", "lessor": mo.pk,
        "tenant": tenant.pk, "date_from": "2026-02-01", "date_to": "2027-01-31", "purpose": "Склад",
        "ob-object": premise.pk, "ob-area": "40", "ob-method": method.pk, "ob-periodicity": "month",
        "ob-due_rule": "advance", "ob-due_day": "10", "ob-p_area": "40", "ob-p_k_location": "1", "ob-p_k_purpose": "1",
    }
    # без параметра методики — ошибка
    response = client.post(reverse("property-contract-create"), {**data, "ob-p_k_purpose": ""})
    assert response.status_code == 200
    assert "Укажите параметры расчёта" in response.content.decode()
    response = client.post(reverse("property-contract-create"), data)
    assert response.status_code == 302
    contract = LeaseContract.objects.get(subsystem=demo, tenant=tenant, purpose="Склад")
    assert contract.status == LeaseContract.Status.DRAFT
    detail = reverse("property-contract-detail", args=[contract.pk])
    client.post(detail, {"action": "activate"})
    client.post(detail, {"action": "accrue", "day": "2026-03-31"})
    ob = contract.obligations.get()
    # 40 × 1500 / 12 = 5000 в месяц
    assert list(ob.accruals.filter(kind="principal").values_list("amount", flat=True)) == [Decimal("5000.00")] * 2
    client.post(detail, {"action": "agreement", "number": "1", "signed_at": "2026-03-20", "effective_from": "2026-03-01",
                         "description": "Площадь 50", "p_area": "50", "p_k_location": "1", "p_k_purpose": "1"})
    adj = ob.accruals.get(kind="adjustment")
    assert adj.amount == Decimal("1250.00")
    response = client.get(detail + "?tab=accruals")
    assert "Протокол расчёта" in response.content.decode()


def test_method_validation_and_test_calc(client, demo):
    login(client, "prop_lease")
    url = reverse("property-method-create")
    bad = client.post(url, {"code": "x1", "name": "X", "formula": "area * unknown_rate", "params_text": "area — Площадь"})
    assert "Неизвестные имена: unknown_rate" in bad.content.decode()
    test = client.post(url, {"code": "x1", "name": "X", "formula": "area * base_rate", "params_text": "area — Площадь",
                             "action": "test", "t_area": "10"})
    assert test.context["test"]["annual"] == Decimal("15000.00")
    assert not CalcMethod.objects.filter(subsystem=demo, code="x1").exists()
    client.post(url, {"code": "x1", "name": "X", "formula": "area * base_rate", "params_text": "area — Площадь",
                      "is_active": "on"})
    method = CalcMethod.objects.get(subsystem=demo, code="x1")
    assert method.contract_params == [{"code": "area", "label": "Площадь"}]


def test_parameter_value_recalculates(client, demo):
    login(client, "prop_lease")
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    base_rate = CalcParameterValue.objects.get(parameter__subsystem=demo, parameter__code="base_rate").parameter
    client.post(reverse("property-parameters"), {"action": "value", "v-parameter": base_rate.pk,
                                                  "v-valid_from": "2024-02-01", "v-value": "3000", "v-recalc": "on"})
    feb = lease.accruals.get(kind="principal", period_from=date(2024, 2, 1))
    assert feb.adjustments.get().amount == Decimal("13005.00")


def test_indexation_screen_and_finance_rights(client, demo):
    login(client, "prop_finance")
    url = reverse("property-indexation")
    data = {"param_code": "annual_amount", "coefficient": "1.05", "effective_from": "2026-01-01", "contract_kind": "servitude"}
    preview = client.post(url, {**data, "action": "preview"})
    assert "Предпросмотр: 1" in preview.content.decode()
    client.post(url, {**data, "action": "apply"})
    run = IndexationRun.objects.get(subsystem=demo)
    assert len(run.items) == 1
    client.post(url, {"action": "rollback", "run": run.pk})
    run.refresh_from_db()
    assert run.status == "rolled_back"
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    # у отдела учёта на договоры только просмотр
    assert client.post(reverse("property-contract-detail", args=[lease.pk]), {"action": "activate"}).status_code == 403
    assert client.get(reverse("property-contract-create")).status_code == 403


def test_accrual_run_idempotent(client, demo):
    login(client, "prop_finance")
    before = PropertyAccrual.objects.filter(contract__subsystem=demo).count()
    response = client.post(reverse("property-accruals"), {"period": "2026-01"})
    assert response.status_code == 200
    assert PropertyAccrual.objects.filter(contract__subsystem=demo).count() == before

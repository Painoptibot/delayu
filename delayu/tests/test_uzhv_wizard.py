"""Мастера создания УЖВ."""
import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from delayu.forms_uzhv import (
    HousingAppealRegisterForm,
    HousingQueueCaseForm,
    MunicipalBuildingForm,
)
from delayu.forms_uzhv_wizard import UzhvChainWizardForm
from delayu.models import Organization, Role, Subsystem, SubsystemMembership
from delayu.models_uzhv import HousingAppeal, HousingCitizen, HousingQueueCase

User = get_user_model()


@pytest.fixture
def uzhv_wizard_ctx(db):
    from delayu.models import ModuleCatalog, RoleModulePermission, SubsystemModule

    sub = Subsystem.objects.create(code="uzhv_w", name="УЖВ W", industry_template="uzhv")
    org = Organization.objects.create(subsystem=sub, name="O", code="o")
    role = Role.objects.create(subsystem=sub, code="uzhv_admin", name="Admin")
    user = User.objects.create_user("wizard_user", password="pass")
    for code in ("M22", "M24", "M07"):
        mod, _ = ModuleCatalog.objects.get_or_create(
            code=code, defaults={"name": code, "group": "ops"}
        )
        SubsystemModule.objects.get_or_create(subsystem=sub, module=mod, defaults={"enabled": True})
        RoleModulePermission.objects.get_or_create(
            role=role,
            module=mod,
            defaults={"can_view": True, "can_create": True, "can_change": True},
        )
    SubsystemMembership.objects.create(
        user=user, subsystem=sub, organization=org, role=role, is_default=True
    )
    return sub, user, Client()


@pytest.mark.django_db
def test_chain_form_requires_name_for_new_citizen(uzhv_wizard_ctx):
    sub, _, _ = uzhv_wizard_ctx
    form = UzhvChainWizardForm(
        {"citizen_mode": "new", "create_case": False, "create_appeal": False},
        subsystem=sub,
    )
    assert not form.is_valid()
    assert "last_name" in form.errors


@pytest.mark.django_db
def test_create_hub_and_chain_post(uzhv_wizard_ctx):
    sub, user, client = uzhv_wizard_ctx
    client.force_login(user)
    session = client.session
    session["active_subsystem_id"] = sub.pk
    session.save()

    hub = client.get(reverse("uzhv-create-hub"))
    assert hub.status_code == 200

    resp = client.post(
        reverse("uzhv-create-chain"),
        {
            "citizen_mode": "new",
            "last_name": "Иванов",
            "first_name": "Иван",
            "create_case": "on",
            "case_category": HousingQueueCase.Category.GENERAL,
            "case_status": HousingQueueCase.Status.REGISTERED,
            "create_appeal": "on",
            "appeal_subject": "Вопрос по жилью",
            "received_at": "2026-05-27",
        },
    )
    assert resp.status_code == 302
    assert HousingCitizen.objects.filter(subsystem=sub, last_name="Иванов").exists()
    assert HousingQueueCase.objects.filter(subsystem=sub).exists()
    assert HousingAppeal.objects.filter(subsystem=sub).exists()


@pytest.mark.django_db
def test_lookup_fields_skip_full_registry_and_assignee_is_user(uzhv_wizard_ctx):
    sub, user, client = uzhv_wizard_ctx
    user.last_name = "Тестов"
    user.first_name = "Иван"
    user.save()
    for index in range(25):
        HousingCitizen.objects.create(
            subsystem=sub, last_name=f"Реестров{index}", first_name="Пётр"
        )
    HousingCitizen.objects.create(
        subsystem=sub, last_name="Уникальный", first_name="Поиск", snils="111-222-333 44"
    )

    case_form = HousingQueueCaseForm(subsystem=sub)
    citizen_html = str(case_form["citizen"])
    assert citizen_html.count("<option") == 1
    assert "uzhv-lookup" in citizen_html
    assert "Реестров0" not in citizen_html
    assert case_form["assignee"].label == "Исполнитель по делу"
    assert "Тестов Иван (wizard_user)" in str(case_form["assignee"])

    appeal_form = HousingAppealRegisterForm(subsystem=sub)
    assert appeal_form["citizen"].label == "Гражданин"
    assert appeal_form["housing_case"].label == "Учётное дело"
    assert str(appeal_form["citizen"]).count("<option") == 1
    assert appeal_form["assignee"].label == "Исполнитель"

    building_form = MunicipalBuildingForm()
    assert building_form["condition"].label == "Состояние"
    assert building_form["notes"].label == "Примечание"

    client.force_login(user)
    found = client.get(reverse("uzhv-lookup"), {"kind": "citizen", "q": "Уникальный"})
    assert found.status_code == 200
    payload = found.json()["results"]
    assert len(payload) == 1
    assert "Уникальный Поиск" in payload[0]["text"]
    assert "СНИЛС" in payload[0]["text"]
    dumped = client.get(reverse("uzhv-lookup"), {"kind": "citizen", "q": ""})
    assert dumped.json()["results"] == []

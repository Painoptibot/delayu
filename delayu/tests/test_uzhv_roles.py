import pytest

from delayu.forms_roles import RoleEditForm
from delayu.models import Role, Subsystem
from delayu.services.uzhv_roles import perm_for_role


def test_uzhv_admin_can_create_citizens_m22():
    p = perm_for_role("uzhv_admin", "M22")
    assert p["can_view"] is True
    assert p["can_create"] is True
    assert p["can_change"] is True


def test_support_chat_open_to_every_uzhv_role():
    for code in (
        "uzhv_admin",
        "uzhv_head",
        "uzhv_deputy",
        "uzhv_manager",
        "uzhv_queue_spec",
        "uzhv_social_spec",
        "uzhv_orphan_spec",
        "uzhv_contract_spec",
        "uzhv_fund_spec",
        "uzhv_inspector",
        "uzhv_appeals_spec",
        "uzhv_report_spec",
        "uzhv_hire_spec",
        "uzhv_resettle_spec",
        "uzhv_hire_resettle_spec",
        "uzhv_office_spec",
        "uzhv_specialist",
        "uzhv_viewer",
    ):
        perm = perm_for_role(code, "U04")
        assert perm["can_view"] is True, code
        assert perm["can_create"] is True, code


def test_support_reply_is_for_staff_only():
    assert perm_for_role("uzhv_viewer", "U04")["can_change"] is False
    assert perm_for_role("uzhv_head", "U04")["can_change"] is True
    assert perm_for_role("uzhv_admin", "U04")["can_change"] is True


def test_odysseus_workspace_is_for_uzhv_admin():
    admin = perm_for_role("uzhv_admin", "M87")
    assert admin["can_view"] is True
    assert admin["can_change"] is True
    assert perm_for_role("uzhv_head", "M87")["can_view"] is False
    assert perm_for_role("uzhv_viewer", "M87")["can_view"] is False
    assert perm_for_role("uzhv_fund_spec", "M87")["can_view"] is False


def test_documents_section_is_a_separate_module():
    from delayu.services.uzhv_roles import url_in_department

    for code in (
        "uzhv_queue_spec",
        "uzhv_fund_spec",
        "uzhv_contract_spec",
        "uzhv_hire_spec",
        "uzhv_resettle_spec",
        "uzhv_appeals_spec",
        "uzhv_viewer",
        "uzhv_admin",
    ):
        perm = perm_for_role(code, "U05")
        assert perm["can_view"] is True, code
    assert perm_for_role("uzhv_viewer", "U05")["can_create"] is False
    assert perm_for_role("uzhv_queue_spec", "U05")["can_change"] is False
    assert perm_for_role("uzhv_admin", "U05")["can_change"] is True
    assert url_in_department("uzhv_orphan_spec", "uzhv-documents")
    assert url_in_department("uzhv_orphan_spec", "uzhv-document-detail")
    assert url_in_department("uzhv_report_spec", "uzhv-documents")
    assert not url_in_department("uzhv_orphan_spec", "uzhv-contracts")


def test_department_roles_keep_their_own_sections():
    from delayu.services.uzhv_roles import url_in_department

    assert url_in_department("uzhv_orphan_spec", "uzhv-orphans")
    assert url_in_department("uzhv_orphan_spec", "uzhv-orphan-edit")
    assert not url_in_department("uzhv_orphan_spec", "uzhv-contracts")
    assert not url_in_department("uzhv_orphan_spec", "uzhv-cases")
    assert url_in_department("uzhv_contract_spec", "uzhv-contracts")
    assert url_in_department("uzhv_contract_spec", "uzhv-personal-accounts")
    assert not url_in_department("uzhv_contract_spec", "uzhv-orphans")
    assert url_in_department("uzhv_queue_spec", "uzhv-cases")
    assert not url_in_department("uzhv_queue_spec", "uzhv-inspections")
    assert url_in_department("uzhv_social_spec", "uzhv-cases")
    assert url_in_department("uzhv_social_spec", "uzhv-young-families")
    assert url_in_department("uzhv_social_spec", "uzhv-orphans")
    assert not url_in_department("uzhv_social_spec", "uzhv-inspections")
    assert not url_in_department("uzhv_social_spec", "uzhv-contracts")
    assert not url_in_department("uzhv_social_spec", "uzhv-resettlement")
    assert url_in_department("uzhv_head", "uzhv-contracts")
    assert url_in_department("uzhv_admin", "platform-users")
    assert url_in_department("uzhv_hire_spec", "uzhv-contracts")
    assert url_in_department("uzhv_hire_spec", "uzhv-fund")
    assert not url_in_department("uzhv_hire_spec", "uzhv-resettlement")
    assert not url_in_department("uzhv_hire_spec", "uzhv-unfit-premises")
    assert url_in_department("uzhv_resettle_spec", "uzhv-resettlement")
    assert url_in_department("uzhv_resettle_spec", "uzhv-resettlement-decrees")
    assert not url_in_department("uzhv_inspector", "uzhv-resettlement-decrees")
    assert url_in_department("uzhv_resettle_spec", "uzhv-unfit-premises")
    assert not url_in_department("uzhv_resettle_spec", "uzhv-contracts")
    assert url_in_department("uzhv_hire_resettle_spec", "uzhv-contracts")
    assert url_in_department("uzhv_hire_resettle_spec", "uzhv-fund")
    assert url_in_department("uzhv_hire_resettle_spec", "uzhv-resettlement")
    assert url_in_department("uzhv_hire_resettle_spec", "uzhv-resettlement-decrees")
    assert url_in_department("uzhv_hire_resettle_spec", "uzhv-unfit-premises")
    assert not url_in_department("uzhv_hire_resettle_spec", "uzhv-inspections")
    assert not url_in_department("uzhv_hire_resettle_spec", "uzhv-cases")
    assert url_in_department("uzhv_office_spec", "uzhv-appeals")
    assert url_in_department("uzhv_office_spec", "uzhv-reports")
    assert not url_in_department("uzhv_office_spec", "uzhv-cases")
    assert not url_in_department("uzhv_contract_spec", "uzhv-resettlement")
    assert url_in_department("uzhv_contract_spec", "uzhv-premise-detail")
    assert url_in_department("uzhv_contract_spec", "uzhv-premise-modal")
    assert not url_in_department("uzhv_contract_spec", "uzhv-premise-edit")
    assert not url_in_department("uzhv_contract_spec", "uzhv-fund-exchange")
    assert url_in_department("uzhv_inspector", "uzhv-building-detail")
    assert not url_in_department("uzhv_inspector", "uzhv-building-edit")
    from delayu.services.uzhv_roles import fund_edit_denied

    assert fund_edit_denied("uzhv_contract_spec")
    assert fund_edit_denied("uzhv_appeals_spec")
    assert not fund_edit_denied("uzhv_fund_spec")
    assert perm_for_role("uzhv_viewer", "U01")["can_change"] is False


def test_specialist_does_not_see_platform_modules():
    assert perm_for_role("uzhv_queue_spec", "M10")["can_view"] is False
    assert perm_for_role("uzhv_orphan_spec", "M05")["can_view"] is False
    assert perm_for_role("uzhv_orphan_spec", "M22")["can_view"] is True
    assert perm_for_role("uzhv_head", "M07")["can_view"] is True
    assert perm_for_role("uzhv_head", "M07")["can_change"] is True
    assert perm_for_role("uzhv_queue_spec", "M07")["can_delete"] is False
    assert perm_for_role("uzhv_admin", "M07")["can_view"] is True
    assert perm_for_role("uzhv_viewer", "M01")["can_view"] is False


def test_uzhv_admin_denied_integrations():
    p = perm_for_role("uzhv_admin", "M42")
    assert p["can_view"] is False


@pytest.mark.django_db
def test_letter_staff_gets_role_and_position():
    from django.contrib.auth import get_user_model

    from delayu.models import Organization, Role, SubsystemMembership
    from delayu.services.uzhv_letter_staff import provision_letter_staff

    User = get_user_model()
    from delayu.services.uzhv_roles import ROLE_SPECS

    sub = Subsystem.objects.create(code="uzhv", name="УЖВ", industry_template="uzhv", status="active")
    Organization.objects.create(subsystem=sub, code="uzhv", name="Управление по жилищным вопросам")
    for code, spec in ROLE_SPECS.items():
        Role.objects.create(subsystem=sub, code=code, name=spec["label"], is_system=bool(spec.get("system")))

    created = provision_letter_staff(sub)
    assert "i.ananko" in created
    assert "drudakov" in created
    assert len(created) == 13

    ananko = User.objects.get(username="i.ananko")
    assert ananko.email == "i.ananko@krd.ru"
    assert ananko.check_password("i.ananko")
    assert ananko.delayu_profile.middle_name == "Владимировна"
    assert ananko.delayu_profile.position_title == "Заведующий сектором"
    assert ananko.delayu_profile.department_text == "Сектор № 1"
    membership = SubsystemMembership.objects.get(user=ananko, subsystem=sub, is_default=True)
    assert membership.role.code == "uzhv_queue_spec"
    assert ananko.assignments.get().department.manager_id == ananko.pk

    burnaeva = User.objects.get(username="n.burnaeva")
    assert burnaeva.subsystem_memberships.get().role.code == "uzhv_hire_spec"
    assert burnaeva.delayu_profile.position_title == "Главный специалист"
    garmash = User.objects.get(username="e.garmash")
    assert garmash.subsystem_memberships.get().role.code == "uzhv_office_spec"
    assert garmash.assignments.get().department.name == "Общий отдел"
    pogodaeva = User.objects.get(username="g.pogodaeva")
    assert pogodaeva.subsystem_memberships.get().role.code == "uzhv_orphan_spec"
    assert pogodaeva.assignments.count() == 0

    rudakov = User.objects.get(username="drudakov")
    assert rudakov.email == "drudakov@krd.ru"
    assert rudakov.delayu_profile.middle_name == "Борисович"
    assert rudakov.delayu_profile.gender == "m"
    assert rudakov.subsystem_memberships.get().role.code == "uzhv_social_spec"
    arefeva = User.objects.get(username="e.arefeva")
    assert arefeva.delayu_profile.gender == "f"
    assert arefeva.subsystem_memberships.get().role.code == "uzhv_hire_spec"
    gromov = User.objects.get(username="a.gromov")
    assert gromov.delayu_profile.gender == "m"
    assert gromov.subsystem_memberships.get().role.code == "uzhv_inspector"
    nelepova = User.objects.get(username="i.nelepova")
    assert nelepova.subsystem_memberships.get().role.code == "uzhv_hire_resettle_spec"
    assert nelepova.delayu_profile.department_text.startswith("Договоры найма")
    kulikova = User.objects.get(username="m.kulikova")
    assert kulikova.last_name == "Куликова"
    assert kulikova.delayu_profile.middle_name == "Черсуевна"
    assert kulikova.subsystem_memberships.get().role.code == "uzhv_resettle_spec"

    again = provision_letter_staff(sub)
    assert again == []
    assert User.objects.filter(username="i.ananko").count() == 1


@pytest.mark.django_db
def test_role_edit_form_init_without_attribute_error():
    sub = Subsystem.objects.create(code="uzhv_t", name="T", industry_template="uzhv")
    role = Role.objects.create(subsystem=sub, code="custom", name="Custom")
    form = RoleEditForm(instance=role, subsystem=sub)
    assert "code" in form.fields

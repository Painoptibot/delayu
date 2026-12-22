import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.menu import build_menu_for_membership
from delayu.models import (
    ModuleCatalog,
    Organization,
    Role,
    Subsystem,
    SubsystemMembership,
)
from delayu.services.access import user_can
from delayu.services.property_roles import CONTOUR_CODES
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def seeded(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def _login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def _menu_urls(membership):
    return {item.get("url") for item in build_menu_for_membership(membership) if item.get("url")}


@pytest.mark.django_db
def test_template_choice_and_module_codes():
    field = Subsystem._meta.get_field("industry_template")
    assert "property" in [value for value, _label in field.choices]
    codes = set(ModuleCatalog.objects.filter(code__in=CONTOUR_CODES).values_list("code", flat=True))
    assert codes == set(CONTOUR_CODES)


@pytest.mark.django_db
def test_switch_to_property_redirects_to_hub(client):
    user = User.objects.create_user("prop_switch", password="x")
    sub = Subsystem.objects.create(code="prop-sw", name="Prop", industry_template="property", status="active")
    org = Organization.objects.create(subsystem=sub, code="main", name="Main")
    role = Role.objects.create(subsystem=sub, code="prop_user", name="Prop user")
    membership = SubsystemMembership.objects.create(user=user, subsystem=sub, organization=org, role=role)
    client.force_login(user)

    response = client.post(reverse("platform-switch-subsystem"), {"membership_id": membership.pk})

    assert response.status_code == 302
    assert response["Location"] == reverse("property-hub")


def test_seed_is_idempotent(seeded):
    call_command("seed_property", verbosity=0)
    assert Subsystem.objects.filter(code="property-krd").count() == 1
    assert Role.objects.filter(subsystem=seeded).count() == 12


def test_role_matrix(seeded):
    registry = User.objects.get(username="prop_registry")
    assert user_can(registry, "P01", "change")
    assert user_can(registry, "P01", "delete")
    assert not user_can(registry, "P05", "view")

    finance = User.objects.get(username="prop_finance")
    assert user_can(finance, "P05", "change")
    assert user_can(finance, "P01", "view")
    assert not user_can(finance, "P01", "change")

    holder = User.objects.get(username="prop_holder")
    assert user_can(holder, "P08", "create")
    assert not any(user_can(holder, code, "view") for code in CONTOUR_CODES if code != "P08")
    assert not user_can(holder, "M22", "view")

    admin = User.objects.get(username="prop_admin")
    assert all(user_can(admin, code, "delete") for code in CONTOUR_CODES)


def test_hub_shows_only_allowed_modules(client, seeded):
    _login(client, "prop_registry")
    response = client.get(reverse("property-hub"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-module="P01"' in html
    assert 'data-module="P05"' not in html


def test_hub_for_holder_shows_cabinet_only(client, seeded):
    _login(client, "prop_holder")
    response = client.get(reverse("property-hub"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-module="P08"' in html
    assert 'data-module="P01"' not in html


def test_hub_requires_property_contour(client, seeded):
    user = User.objects.create_user("invest_only", password="x")
    sub = Subsystem.objects.create(code="inv-x", name="Inv", industry_template="invest", status="active")
    org = Organization.objects.create(subsystem=sub, code="main", name="Main")
    role = Role.objects.create(subsystem=sub, code="invest_user", name="Invest user")
    SubsystemMembership.objects.create(user=user, subsystem=sub, organization=org, role=role, is_default=True)
    client.force_login(user)

    response = client.get(reverse("property-hub"))

    assert response.status_code in (302, 403)


def test_property_user_cannot_switch_to_another_contour(client, seeded):
    user = User.objects.get(username="prop_registry")
    other = Subsystem.objects.create(
        code="uzhv-x", name="Чужой контур УЖВ", industry_template="uzhv", status="active"
    )
    org = Organization.objects.create(subsystem=other, code="main", name="Main")
    role = Role.objects.create(subsystem=other, code="uzhv_user", name="User")
    foreign = SubsystemMembership.objects.create(
        user=user, subsystem=other, organization=org, role=role, is_default=False
    )
    client.force_login(user)

    response = client.post(reverse("platform-switch-subsystem"), {"membership_id": foreign.pk})

    assert response.status_code == 404
    home = client.get(reverse("platform-home"), follow=True)
    html = home.content.decode()
    assert "Чужой контур УЖВ" not in html


def test_menu_section_only_in_property_contour(seeded):
    membership = SubsystemMembership.objects.get(user__username="prop_registry", subsystem=seeded)
    assert "property-hub" in _menu_urls(membership)

    user = User.objects.create_user("invest_menu", password="x")
    sub = Subsystem.objects.create(code="inv-m", name="Inv", industry_template="invest", status="active")
    org = Organization.objects.create(subsystem=sub, code="main", name="Main")
    role = Role.objects.create(subsystem=sub, code="invest_admin", name="Admin")
    other = SubsystemMembership.objects.create(user=user, subsystem=sub, organization=org, role=role)
    assert "property-hub" not in _menu_urls(other)

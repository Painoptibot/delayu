"""Мастер создания пользователя M03."""
import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from delayu.models import Organization, Role, Subsystem, SubsystemMembership
from delayu.models_business import UserProfile

User = get_user_model()


@pytest.fixture
def users_admin(db):
    subsystem = Subsystem.objects.create(
        code="users-wiz", name="Контур", status="active", industry_template="uzhv"
    )
    other = Subsystem.objects.create(
        code="users-other", name="Другой", status="active", industry_template="uzhv"
    )
    org = Organization.objects.create(subsystem=subsystem, code="main", name="Организация")
    other_org = Organization.objects.create(subsystem=other, code="main", name="Чужая")
    role = Role.objects.create(subsystem=subsystem, code="clerk", name="Специалист")
    other_role = Role.objects.create(subsystem=other, code="clerk", name="Чужой")
    admin = User.objects.create_user("users_admin", password="pass", is_superuser=True)
    existing = User.objects.create_user(
        "existing_user", password="pass", first_name="Старый", last_name="Сотрудник"
    )
    SubsystemMembership.objects.create(
        user=admin, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    SubsystemMembership.objects.create(
        user=existing, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    UserProfile.objects.create(user=existing, position_title="Инспектор")
    client = Client()
    client.force_login(admin)
    return {
        "client": client,
        "org": org,
        "role": role,
        "other_org": other_org,
        "other_role": other_role,
        "existing": existing,
        "subsystem": subsystem,
    }


def _payload(ctx, **overrides):
    data = {
        "username": "new_clerk",
        "email": "new.clerk@example.com",
        "password1": "Probe-Pass-91",
        "password2": "Probe-Pass-91",
        "first_name": "Новый",
        "last_name": "Сотрудник",
        "organization": str(ctx["org"].pk),
        "role": str(ctx["role"].pk),
        "timezone": "Europe/Moscow",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_valid_wizard_creates_user_and_returns_to_list(users_admin):
    client = users_admin["client"]
    response = client.post(reverse("platform-user-create"), _payload(users_admin))
    assert response.status_code == 302
    assert response["Location"] == reverse("platform-users")
    created = User.objects.get(username="new_clerk")
    membership = SubsystemMembership.objects.get(user=created)
    assert membership.subsystem_id == users_admin["subsystem"].id
    assert membership.organization_id == users_admin["org"].id
    assert membership.role_id == users_admin["role"].id
    existing = User.objects.get(pk=users_admin["existing"].pk)
    assert existing.first_name == "Старый"
    assert existing.last_name == "Сотрудник"
    listing = client.get(response["Location"])
    html = listing.content.decode()
    assert "Пользователь new_clerk создан." in html
    assert "new_clerk" in html


@pytest.mark.django_db
def test_invalid_wizard_keeps_errors_and_does_not_touch_existing_user(users_admin):
    client = users_admin["client"]
    response = client.post(
        reverse("platform-user-create"),
        _payload(users_admin, username="existing_user", password2="Mismatch-1"),
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert User.objects.filter(username="new_clerk").count() == 0
    existing = User.objects.get(pk=users_admin["existing"].pk)
    assert existing.first_name == "Старый"
    assert existing.email == ""
    assert "existing_user" in html
    assert "Пользователь с таким логином уже существует." in html
    assert "Пароли не совпадают." in html


@pytest.mark.django_db
def test_wizard_rejects_role_from_another_contour(users_admin):
    client = users_admin["client"]
    response = client.post(
        reverse("platform-user-create"),
        _payload(
            users_admin,
            organization=str(users_admin["other_org"].pk),
            role=str(users_admin["other_role"].pk),
        ),
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert not User.objects.filter(username="new_clerk").exists()
    assert "new_clerk" in html
    assert "Пользователь не создан" in html

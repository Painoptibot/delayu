from unittest.mock import patch

import pytest

from delayu.models import Organization, Role, Subsystem, SubsystemMembership
from delayu.models_business import UserProfile
from delayu.services.staff_registration_mail import (
    ensure_staff_registration_template,
    notify_staff_registered,
)
from delayu.services.users import create_user_with_membership
from django.contrib.auth import get_user_model

User = get_user_model()


@pytest.fixture
def uzhv(db):
    subsystem = Subsystem.objects.create(code="uzhv", name="УЖВ", industry_template="uzhv")
    org = Organization.objects.create(subsystem=subsystem, code="uzhv", name="УЖВ")
    role = Role.objects.create(subsystem=subsystem, code="uzhv_inspector", name="Инспектор")
    return subsystem, org, role


@pytest.mark.django_db
def test_registration_template_fills_login_and_password(uzhv):
    subsystem, org, role = uzhv
    user = User.objects.create_user(
        "a.gromov",
        email="a.gromov@krd.ru",
        password="x",
        first_name="Артур",
        last_name="Громов",
    )
    UserProfile.objects.create(user=user, middle_name="Игоревич")
    SubsystemMembership.objects.create(
        user=user, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    ensure_staff_registration_template(subsystem)
    with patch("delayu.services.notify_dispatch.send_mail_message", return_value=(True, "")) as send:
        assert notify_staff_registered(user, password="Test-Pass-1")
    kwargs = send.call_args.kwargs
    assert kwargs["to_addrs"] == ["a.gromov@krd.ru"]
    assert kwargs["subject"] == "Регистрация в АИС УЖВ"
    assert kwargs["event_code"] == "staff_registered"
    assert "Артур Игоревич" in kwargs["body"]
    assert "Логин: a.gromov" in kwargs["body"]
    assert "Пароль: Test-Pass-1" in kwargs["body"]
    assert "жилищный контроль и надзор" in kwargs["body"]


@pytest.mark.django_db(transaction=True)
def test_new_account_sends_registration_mail_after_save():
    subsystem = Subsystem.objects.create(code="uzhv", name="УЖВ", industry_template="uzhv")
    org = Organization.objects.create(subsystem=subsystem, code="uzhv", name="УЖВ")
    role = Role.objects.create(subsystem=subsystem, code="uzhv_hire_spec", name="Найм")
    with patch("delayu.services.notify_dispatch.send_mail_message", return_value=(True, "")) as send:
        create_user_with_membership(
            subsystem=subsystem,
            username="e.arefeva",
            email="e.arefeva@krd.ru",
            password="Test-Pass-2",
            first_name="Елена",
            last_name="Арефьева",
            organization=org,
            role=role,
            profile_data={"middle_name": "Николаевна"},
        )
    assert send.called
    assert "договоры найма и муниципальный жилищный фонд" in send.call_args.kwargs["body"]

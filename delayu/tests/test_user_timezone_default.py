import pytest
from django.contrib.auth import get_user_model

from delayu.forms_users import DEFAULT_TIMEZONE, UserEditForm
from delayu.models import Organization, Role, Subsystem, SubsystemMembership
from delayu.models_business import UserProfile

User = get_user_model()


@pytest.mark.django_db
def test_admin_user_form_fills_moscow_when_timezone_is_empty():
    subsystem = Subsystem.objects.create(code="uzhv-tz", name="УЖВ", industry_template="uzhv")
    org = Organization.objects.create(subsystem=subsystem, code="main", name="Орг")
    role = Role.objects.create(subsystem=subsystem, code="admin", name="Администратор")
    user = User.objects.create_user("tz-user", "tz@example.com", "x", first_name="Старое")
    membership = SubsystemMembership.objects.create(
        user=user, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    profile = UserProfile.objects.create(user=user, timezone="")

    form = UserEditForm(user=user, membership=membership, subsystem=subsystem)
    assert form.fields["timezone"].initial == DEFAULT_TIMEZONE
    html = str(form["timezone"])
    assert "Москва (МСК)" in html
    assert "selected" in html

    data = {}
    for name, field in form.fields.items():
        value = field.initial
        if value is None:
            value = ""
        data[name] = value
    data["timezone"] = ""
    data["first_name"] = "Иван"
    data["is_active"] = "on"

    bound = UserEditForm(data, user=user, membership=membership, subsystem=subsystem)
    assert bound.is_valid(), bound.errors
    assert bound.cleaned_data["timezone"] == "Europe/Moscow"
    bound.save()
    profile.refresh_from_db()
    user.refresh_from_db()
    assert profile.timezone == "Europe/Moscow"
    assert user.first_name == "Иван"

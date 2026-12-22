import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from delayu.models import Organization, Role, Subsystem, SubsystemMembership
from delayu.services.backlog_vote import ITEMS

User = get_user_model()


def _member(username, template="uzhv"):
    subsystem = Subsystem.objects.create(
        code=f"{template}-{username}",
        name=username,
        industry_template=template,
    )
    org = Organization.objects.create(subsystem=subsystem, code="main", name="Орг")
    role = Role.objects.create(subsystem=subsystem, code="spec", name="Специалист")
    user = User.objects.create_user(username, f"{username}@example.com", "x")
    SubsystemMembership.objects.create(
        user=user, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    return user


@pytest.mark.django_db
def test_staff_vote_is_one_choice_and_counts_are_shared(client):
    first = _member("vote1")
    second = _member("vote2")
    url = reverse("uzhv-backlog-vote")
    code = ITEMS[0]["code"]

    client.force_login(first)
    response = client.post(url, {"item": code, "choice": "yes"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "item": code, "mine": "yes", "yes": 1, "no": 0}

    response = client.post(url, {"item": code, "choice": "no"})
    assert response.json()["yes"] == 0
    assert response.json()["no"] == 1

    client.force_login(second)
    response = client.post(url, {"item": code, "choice": "yes"})
    body = response.json()
    assert body["yes"] == 1
    assert body["no"] == 1
    assert len(ITEMS) == 15


@pytest.mark.django_db
def test_vote_panel_is_only_for_uzhv_staff(client):
    outsider = _member("fuel", template="fuel")
    client.force_login(outsider)
    denied = client.post(reverse("uzhv-backlog-vote"), {"item": ITEMS[0]["code"], "choice": "yes"})
    assert denied.status_code == 403

    staff = _member("uzhv")
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    client.force_login(staff)
    page = client.get(reverse("platform-home"), follow=True)
    assert page.status_code == 200
    html = page.content.decode()
    assert "delayuBacklogVote" not in html
    assert "пунктов ·" not in html

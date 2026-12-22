import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import LeaseContract, PropertyAppeal, Subsystem, TenantAccess
from delayu.services import property_tenant as svc
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
T = TenantAccess


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def contract(demo):
    return LeaseContract.objects.select_related("tenant").get(subsystem=demo, number="А-17/2024")


def test_demo_access_and_appeal(demo):
    user = User.objects.get(username="prop_tenant")
    access = T.objects.get(user=user)
    assert access.status == T.Status.ACTIVE and access.via_esia and access.subject == contract(demo).tenant
    assert list(svc.tenant_subjects(demo, user)) == [access.subject]
    appeal = PropertyAppeal.objects.get(subsystem=demo, author_user=user)
    assert appeal.channel == PropertyAppeal.Channel.CABINET and appeal.contract == contract(demo) and appeal.object


def test_access_rules(demo):
    user = User.objects.create_user("tenant2", password="x")
    c = contract(demo)
    with pytest.raises(svc.TenantError, match="не найден"):
        svc.request_access(demo, user, inn="0000000000", contract_number=c.number)
    access = svc.request_access(demo, user, inn=c.tenant.inn, contract_number=c.number)
    with pytest.raises(svc.TenantError, match="на проверке"):
        svc.request_access(demo, user, inn=c.tenant.inn, contract_number=c.number)
    assert not svc.tenant_subjects(demo, user).exists()
    with pytest.raises(svc.TenantError, match="причину"):
        svc.reject(access, user=None, note="")
    svc.reject(access, user=None, note="Нет доверенности")
    access = svc.request_access(demo, user, inn=c.tenant.inn, contract_number=c.number)
    assert access.status == T.Status.PENDING and not access.note
    svc.approve(access, user=None)
    assert svc.tenant_subjects(demo, user).get() == c.tenant
    svc.revoke(access, user=None, note="Доверенность истекла")
    assert not svc.tenant_subjects(demo, user).exists()
    other = LeaseContract.objects.filter(subsystem=demo).exclude(tenant=c.tenant).first()
    if other is not None:
        with pytest.raises(svc.TenantError, match="другого арендатора"):
            svc.ask(demo, user, subject=c.tenant, contract=other, summary="x")


def test_cabinet_views(client, demo):
    c = contract(demo)
    client.force_login(User.objects.get(username="prop_tenant"))
    resp = client.get(reverse("property-tenant"))
    assert resp.status_code == 200 and [r["contract"] for r in resp.context["rows"]] == [c]
    url = reverse("property-tenant-contract", args=[c.pk])
    assert client.get(url).status_code == 200
    assert client.get(url, {"export": "statement"}).status_code == 200
    resp = client.get(url, {"export": "reconciliation", "start": "2026-01-01", "end": "2026-11-12"})
    assert resp.status_code == 200 and resp.content[:2] == b"PK"
    resp = client.get(url, {"export": "receipt", "amount": "1500.50"})
    assert resp.status_code == 200 and resp.content[:4] == b"%PDF"
    foreign = LeaseContract.objects.filter(subsystem=demo).exclude(tenant=c.tenant).first()
    if foreign is not None:
        assert client.get(reverse("property-tenant-contract", args=[foreign.pk])).status_code == 404
    client.post(reverse("property-tenant"), {"action": "ask", "subject": c.tenant_id, "contract": c.pk,
                                             "kind": "extract", "summary": "Выписка для банка"})
    assert PropertyAppeal.objects.filter(subsystem=demo, kind=PropertyAppeal.Kind.EXTRACT, channel="cabinet").exists()
    assert client.get(reverse("property-tenant-access")).status_code == 403
    assert client.get(reverse("property-registry")).status_code == 403

    client.force_login(User.objects.get(username="prop_lease"))
    assert client.get(reverse("property-tenant")).status_code == 302
    newcomer = User.objects.create_user("tenant3", password="x")
    access = svc.request_access(demo, newcomer, inn=c.tenant.inn, contract_number=c.number)
    resp = client.get(reverse("property-tenant-access"))
    assert resp.status_code == 200 and access in resp.context["accesses"]
    client.post(reverse("property-tenant-access"), {"access": access.pk, "action": "approve"})
    access.refresh_from_db()
    assert access.status == T.Status.ACTIVE and access.decided_by.username == "prop_lease"

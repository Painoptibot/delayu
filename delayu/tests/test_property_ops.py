import io
import random
from datetime import timedelta

import pytest
from django.conf import settings as dj_settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from delayu.management.commands import property_load_test as load
from delayu.models import (
    AuditLog,
    LeaseContract,
    Payment,
    PaymentAllocation,
    PropertyAccrual,
    PropertyExchange,
    PropertyObject,
    PropertySubject,
    Subsystem,
)
from delayu.models_property_casework import PropertyDecision
from delayu.models_property_ops import (
    PropertyEsuondBatch,
    PropertyOpsQueue,
    PropertyRevenuePlan,
)
from delayu.services import property_claims as pc
from delayu.services import property_egrn as egrn
from delayu.services import property_ops as ops
from delayu.services import property_ops_esuond as esuond_ops
from delayu.services import property_ops_finance as fin_ops
from delayu.services import property_ops_holder as holder_ops
from delayu.services import property_ops_legal as legal_ops
from delayu.services import property_ops_registry as reg_ops
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

QK = PropertyOpsQueue.Kind
QS = PropertyOpsQueue.Status

User = get_user_model()


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def login(client, username):
    client.force_login(User.objects.get(username=username))


@pytest.fixture
def no_2fa(monkeypatch):
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda *a, **k: False)


def premise(demo):
    return PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")


def test_audit_change_download_and_denied(demo, client):
    login(client, "prop_registry")
    before = AuditLog.objects.filter(subsystem=demo).count()
    assert client.get(reverse("property-registry")).status_code == 200
    assert AuditLog.objects.filter(subsystem=demo).count() == before

    response = client.get(reverse("property-registry") + "?export=xlsx&q=школа")
    assert response.status_code == 200
    log = AuditLog.objects.filter(subsystem=demo, action="property.download").latest("pk")
    assert log.payload["view"] == "property-registry" and log.payload["query"]["q"] == "школа"

    response = client.post(reverse("property-egrn-request"), {"ids": [premise(demo).pk]},
                           REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.1.2.3")
    assert response.status_code == 302
    log = AuditLog.objects.filter(subsystem=demo, action="property.change").latest("pk")
    assert log.user.username == "prop_registry" and log.payload["module"] == "P10"
    assert log.payload["fields"] == ["ids"] and log.ip_address == "10.1.2.3"
    assert "csrfmiddlewaretoken" not in log.payload["fields"]

    login(client, "prop_uzhv")
    assert client.post(reverse("property-egrn-request"), {"ids": [premise(demo).pk]}).status_code == 403
    log = AuditLog.objects.filter(subsystem=demo, action="property.denied").latest("pk")
    assert log.user.username == "prop_uzhv" and log.payload["status"] == 403


def test_audit_ignores_spoofed_ip_from_outside(demo, client):
    login(client, "prop_registry")
    client.post(reverse("property-egrn-request"), {"ids": [premise(demo).pk]},
                REMOTE_ADDR="192.0.2.10", HTTP_X_REAL_IP="10.9.9.9")
    assert AuditLog.objects.filter(subsystem=demo, action="property.change").latest("pk").ip_address == "192.0.2.10"


def test_person_pii_hidden_from_readers(demo, client):
    person = PropertySubject.objects.create(subsystem=demo, kind=PropertySubject.Kind.PERSON, name="Иванов Пётр Петрович",
                                            inn="231000000099", phone="+7 900 111-22-33", email="ivanov@demo.example",
                                            legal_address="г. Краснодар, ул. Демонстрационная, 1")
    detail = reverse("property-subject-detail", kwargs={"pk": person.pk})
    listing = reverse("property-subjects") + "?q=Иванов"
    login(client, "prop_viewer")
    for url in (detail, listing):
        page = client.get(url).content.decode()
        assert "Иванов" in page and "231000000099" not in page and "111-22-33" not in page and "ivanov@" not in page
    login(client, "prop_registry")
    page = client.get(detail).content.decode()
    assert "231000000099" in page and "111-22-33" in page and "ivanov@demo.example" in page
    assert "231000000099" in client.get(listing).content.decode()


def test_session_limited_to_working_day(demo, client):
    login(client, "prop_registry")
    assert client.session.get_expiry_age() > 10 * 3600
    assert client.get(reverse("property-registry")).status_code == 200
    assert client.session.get_expiry_age() == 10 * 3600


def test_health_ok_and_problems(demo, tmp_path):
    call_command("property_health", stdout=io.StringIO())
    exchange = egrn.request_extract(premise(demo))
    PropertyExchange.objects.filter(pk=exchange.pk).update(status=PropertyExchange.Status.SENT,
                                                           created_at=timezone.now() - timedelta(days=2))
    with pytest.raises(CommandError, match="без ответа"):
        call_command("property_health", stdout=io.StringIO())
    PropertyExchange.objects.filter(pk=exchange.pk).update(status=PropertyExchange.Status.ANSWERED)

    backups = tmp_path / "backups"
    with pytest.raises(CommandError, match="Резервных копий"):
        call_command("property_health", backup_dir=str(backups), stdout=io.StringIO())
    dump = backups / "daily" / "20261112-023000" / "db.dump"
    dump.parent.mkdir(parents=True)
    dump.write_bytes(b"PGDMP")
    call_command("property_health", backup_dir=str(backups), stdout=io.StringIO())


def test_load_prepare_requires_flag(db, monkeypatch):
    monkeypatch.delenv("DELAYU_LOAD_TEST", raising=False)
    with pytest.raises(CommandError, match="DELAYU_LOAD_TEST"):
        call_command("property_load_test", "prepare", objects=10)


def test_load_prepare_small(db, settings, tmp_path, monkeypatch):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    monkeypatch.setenv("DELAYU_LOAD_TEST", "1")
    call_command("property_load_test", "prepare", objects=2000, years=10, stdout=io.StringIO())
    subsystem = Subsystem.objects.get(code="property-krd")
    migrated = PropertyObject.objects.filter(subsystem=subsystem, legacy_id__regex=r"^\d+$").count()
    assert migrated == 2000
    accruals = PropertyAccrual.objects.filter(contract__subsystem=subsystem, reason=load.REASON)
    payments = Payment.objects.filter(subsystem=subsystem, match_rule=load.REASON)
    assert accruals.exists() and payments.exists()
    assert accruals.filter(period_from__gte=timezone.localdate().replace(day=1)).count() == 0
    assert PaymentAllocation.objects.filter(payment__in=payments).count() == payments.count()
    assert payments.count() < accruals.count()
    counts = (accruals.count(), payments.count())
    call_command("property_load_test", "prepare", objects=2000, years=10, stdout=io.StringIO())
    assert (accruals.count(), payments.count()) == counts


def test_load_scenarios_open_for_their_roles(demo, client):
    command = load.Command()
    data = {
        "objects": list(PropertyObject.objects.filter(subsystem=demo).values_list("pk", flat=True)),
        "contracts": list(LeaseContract.objects.filter(subsystem=demo).values_list("pk", flat=True)),
        "words": ["школа"],
        "pages": {"registry": 1, "contracts": 1, "payments": 1},
    }
    rng = random.Random(1)
    for name, username, _ in load.SCENARIOS:
        client.cookies[dj_settings.SESSION_COOKIE_NAME] = command._session(username)
        url = command._url(name, data, rng)
        assert client.get(url).status_code == 200, (name, url)


def test_refresh_all_creates_queue_items(demo):
    before = PropertyOpsQueue.objects.filter(subsystem=demo).count()
    stats = ops.refresh_all(demo)
    after = PropertyOpsQueue.objects.filter(subsystem=demo).count()
    assert after >= before
    kinds = set(PropertyOpsQueue.objects.filter(subsystem=demo).values_list("kind", flat=True))
    assert kinds & {QK.FREE_FUND, QK.ESUOND, QK.CONTRACT_GAP, QK.APPEAL_SLA}
    assert isinstance(stats.get("free_fund", 0), int)


def test_upsert_dedupe_and_resolve_take(demo):
    user = User.objects.get(username="prop_registry")
    item = ops.upsert_item(demo, QK.NO_CADASTRE, "demo:dedupe", title="Проверка дедупликации", body="1")
    twin = ops.upsert_item(demo, QK.NO_CADASTRE, "demo:dedupe", title="Обновлено", body="2")
    assert item.pk == twin.pk
    assert PropertyOpsQueue.objects.filter(subsystem=demo, fingerprint="demo:dedupe").count() == 1
    assert twin.title == "Обновлено"
    taken = ops.take(item, user)
    assert taken.status == QS.IN_PROGRESS and taken.assignee_id == user.pk
    ops.resolve(taken, user=user, resolution="Выполнено")
    assert PropertyOpsQueue.objects.get(pk=item.pk).status == QS.DONE


def test_precheck_decision_returns_list(demo):
    decision = PropertyDecision.objects.filter(
        subsystem=demo, status=PropertyDecision.Status.SIGNED,
    ).order_by("-pk").first()
    assert decision is not None
    conflicts = reg_ops.precheck_decision(decision)
    assert isinstance(conflicts, list)


def test_claims_blocked_by_active_watch(demo):
    from delayu.models_property_ops import PropertySubjectWatch

    contract = LeaseContract.objects.get(subsystem=demo, legacy_id="demo-lease")
    tenant = contract.tenant
    PropertySubjectWatch.objects.filter(
        subsystem=demo, subject=tenant, status=PropertySubjectWatch.Status.ACTIVE,
    ).update(stop_claims=True)
    tenant.refresh_from_db()
    assert legal_ops.claims_allowed(tenant) is False
    with pytest.raises(pc.ClaimError, match="заблокированы"):
        pc.create_claim(contract, on_date=timezone.localdate(), user=User.objects.get(username="prop_legal"))


def test_mass_claims_skips_bankrupt_tenant(demo):
    from delayu.models_property_ops import PropertySubjectWatch

    contract = LeaseContract.objects.get(subsystem=demo, legacy_id="demo-servitude")
    tenant = contract.tenant
    watch = PropertySubjectWatch.objects.filter(subsystem=demo, subject=tenant, status=PropertySubjectWatch.Status.ACTIVE)
    if watch.exists():
        watch.update(stop_claims=True)
    else:
        PropertySubjectWatch.objects.create(
            subsystem=demo, subject=tenant, kind=PropertySubjectWatch.Kind.BANKRUPTCY,
            stop_claims=True, started_at=timezone.localdate(),
        )
    batch = pc.mass_claims(demo, [contract], on_date=timezone.localdate(), user=User.objects.get(username="prop_legal"))
    assert batch.count == 0
    reasons = [s.get("reason") or "" for s in batch.skipped]
    assert any("заблокированы" in r for r in reasons), reasons


def test_revenue_fact_months(demo):
    year = timezone.localdate().year
    plan = PropertyRevenuePlan.objects.filter(subsystem=demo, year=year).first()
    assert plan is not None and plan.lines.count() >= 2
    fact = fin_ops.revenue_fact(demo, year)
    assert fact["year"] == year
    assert len(fact["months"]) == 12
    assert "accrued" in fact["months"][1]


def test_build_export_esuond(demo):
    before = PropertyEsuondBatch.objects.filter(subsystem=demo).count()
    batch = esuond_ops.build_export(demo)
    assert batch.status == PropertyEsuondBatch.Status.DRAFT
    assert batch.payload["objects"]["count"] > 0
    assert PropertyOpsQueue.objects.filter(subsystem=demo, kind=QK.ESUOND, fingerprint=f"esuond:{batch.pk}").exists()
    assert PropertyEsuondBatch.objects.filter(subsystem=demo).count() >= before


@pytest.mark.parametrize(
    ("url_name", "usernames"),
    [
        ("property-ops-queue", ("prop_admin", "prop_registry", "prop_finance")),
        ("property-ops-revenue", ("prop_admin", "prop_registry", "prop_finance")),
        ("property-ops-free-fund", ("prop_admin", "prop_registry", "prop_finance")),
        ("property-ops-esuond", ("prop_admin", "prop_registry", "prop_finance")),
        ("property-ops-risks", ("prop_admin", "prop_registry")),
    ],
)
def test_ops_views_roles(demo, client, no_2fa, url_name, usernames):
    for username in usernames:
        login(client, username)
        assert client.get(reverse(url_name)).status_code == 200, username


def test_prop_viewer_queue_prop_holder_denied(demo, client, no_2fa):
    login(client, "prop_viewer")
    assert client.get(reverse("property-ops-queue")).status_code == 200
    login(client, "prop_holder")
    assert client.get(reverse("property-ops-queue")).status_code == 403
    denied = AuditLog.objects.filter(subsystem=demo, action="property.denied", user__username="prop_holder").latest("pk")
    assert denied.payload["view"] == "property-ops-queue" and denied.payload["status"] == 403


def test_holder_campaign_limited_to_own_items(demo, client, no_2fa):
    """Внешний балансодержатель не видит и не меняет позиции других учреждений (P08 без права удаления)."""
    from datetime import date
    from decimal import Decimal

    from delayu.models import SubsystemMembership
    from delayu.services import property_holder as ph

    campaign = holder_ops.open_campaign(demo, 2099, date(2099, 1, 31))
    membership = SubsystemMembership.objects.filter(user__username="prop_holder", subsystem=demo).first()
    own = ph.holder_subjects(membership)
    assert own.exists()
    foreign_items = campaign.items.exclude(holder__in=own)
    own_items = campaign.items.filter(holder__in=own)
    assert foreign_items.exists() and own_items.exists()

    login(client, "prop_holder")
    detail = reverse("property-ops-campaign-detail", args=[campaign.pk])
    response = client.get(detail)
    assert response.status_code == 200
    assert {i.holder_id for i in response.context["items"]} <= set(own.values_list("pk", flat=True))

    assert client.get(reverse("property-ops-campaigns")).status_code == 200
    assert client.post(reverse("property-ops-campaigns"), {"year": "2100", "deadline": "2100-01-01"}).status_code == 403
    assert client.post(detail, {"item": foreign_items.first().pk, "reported_balance": "1"}).status_code == 404

    mine = own_items.first()
    assert client.post(detail, {"item": mine.pk, "reported_balance": "1000.00"}).status_code == 302
    mine.refresh_from_db()
    assert mine.reported_balance == Decimal("1000.00")

    login(client, "prop_enterprises")
    response = client.get(detail)
    assert response.status_code == 200
    assert campaign.items.count() == len(response.context["items"])


def test_queue_post_take_resolve(demo, client, no_2fa):
    item = PropertyOpsQueue.objects.filter(subsystem=demo, status__in=(QS.OPEN, QS.IN_PROGRESS)).first()
    assert item is not None
    login(client, "prop_registry")
    url = reverse("property-ops-queue")
    assert client.post(url, {"action": "take", "item": item.pk}).status_code == 302
    item.refresh_from_db()
    assert item.status == QS.IN_PROGRESS
    assert client.post(url, {"action": "resolve", "item": item.pk, "resolution": "Демо-закрытие"}).status_code == 302
    item.refresh_from_db()
    assert item.status == QS.DONE


def test_queue_actions_actual_use_and_auction(demo):
    from delayu.models_property_trades import Auction
    from delayu.services import property_ops_actions as act

    user = get_user_model().objects.get(username="prop_registry")
    lease = LeaseContract.objects.get(subsystem=demo, number="А-17/2024")
    item = ops.upsert_item(
        demo, PropertyOpsQueue.Kind.ACTUAL_USE, "test-actual",
        title="Фактическое пользование", contract=lease, subject=lease.tenant,
    )
    created = act.convert_to_actual_use(item, user=user)
    assert created.kind == LeaseContract.Kind.ACTUAL_USE and created.status == LeaseContract.Status.ACTIVE
    assert created.items.count() == lease.items.count()
    item.refresh_from_db()
    assert item.status == PropertyOpsQueue.Status.DONE and created.number in item.resolution

    obj = lease.items.select_related("object").first().object
    fund = ops.upsert_item(demo, PropertyOpsQueue.Kind.FREE_FUND, f"test-fund-{obj.pk}", title="Свободный фонд", object=obj)
    auction = act.send_to_auction(fund, user=user)
    assert auction.purpose == Auction.Purpose.LEASE and auction.lots.filter(object=obj, lease_years=5).exists()
    fund.refresh_from_db()
    assert fund.status == PropertyOpsQueue.Status.DONE

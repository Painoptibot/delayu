from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import (
    Auction,
    AuctionApplication,
    AuctionLot,
    LeaseContract,
    PrivatizationItem,
    PrivatizationPlan,
    PropertyDisposal,
    PropertyLegalState,
    PropertyObject,
    PropertySubject,
    Subsystem,
)
from delayu.services import property_template_admin as ta
from delayu.services import property_trades as tr
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
A, L, App, I = Auction, AuctionLot, AuctionApplication, PrivatizationItem


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def obj(demo, key):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=f"demo-{key}")


def subject(demo, inn):
    return PropertySubject.objects.get(subsystem=demo, inn=inn)


def tenant(demo):
    return subject(demo, "2310900003")


def jsc(demo):
    return subject(demo, "2310900004")


def school(demo):
    return subject(demo, "2310900001")


def test_demo_plan_marks_registry_and_offer(demo):
    plan = PrivatizationPlan.objects.get(subsystem=demo)
    assert plan.status == PrivatizationPlan.Status.APPROVED and plan.basis.number == "45 п. 3"
    for key in ("boiler", "shop"):
        assert obj(demo, key).legal_states.filter(kind=PropertyLegalState.Kind.PRIVATIZATION_PLAN, date_to=None).exists()
    offer = plan.items.get(method=I.Method.PREEMPTIVE)
    assert offer.status == I.Status.OFFER_SENT and offer.offer_deadline == date(2026, 12, 10)
    assert plan.items.get(object=obj(demo, "boiler")).status == I.Status.IN_PROGRESS
    lease = Auction.objects.get(subsystem=demo, purpose=A.Purpose.LEASE)
    assert lease.status == A.Status.PUBLISHED and lease.notice_number.startswith("2100000")


def test_plan_rules(demo):
    with pytest.raises(tr.TradeError, match="трёх лет"):
        tr.create_plan(demo, year_from=2027, year_to=2030, title="Длинный")
    plan = tr.create_plan(demo, year_from=2030, year_to=2030, title="2030")
    with pytest.raises(tr.TradeError, match="уже в плане"):
        tr.add_plan_item(plan, obj=obj(demo, "boiler"))
    with pytest.raises(tr.TradeError, match="вне планового периода"):
        tr.add_plan_item(plan, obj=obj(demo, "premise"), year=2031)
    with pytest.raises(tr.TradeError, match="арендатора"):
        tr.add_plan_item(plan, obj=obj(demo, "premise"), method=I.Method.PREEMPTIVE)
    with pytest.raises(tr.TradeError, match="нет объектов"):
        tr.approve_plan(plan, number="1", day=timezone.localdate())


def test_preemptive_offer_accept_and_lapse(demo):
    item = PrivatizationItem.objects.get(plan__subsystem=demo, method=I.Method.PREEMPTIVE)
    with pytest.raises(tr.TradeError, match="истёк"):
        tr.accept_offer(item, day=item.offer_deadline + timedelta(days=1))
    with pytest.raises(tr.TradeError, match="ещё не истёк"):
        tr.offer_lapsed(item, day=item.offer_deadline)
    tr.accept_offer(item, day=timezone.localdate())
    item.refresh_from_db()
    shop = obj(demo, "shop")
    assert item.status == I.Status.SOLD and item.sale_price == Decimal(3420000)
    assert shop.status == PropertyObject.Status.EXCLUDED and shop.disposal.kind == PropertyDisposal.Kind.PRIVATIZATION
    assert not shop.legal_states.filter(date_to=None).exists()


def test_offer_lapse_moves_to_auction(demo):
    item = PrivatizationItem.objects.get(plan__subsystem=demo, method=I.Method.PREEMPTIVE)
    tr.offer_lapsed(item, day=item.offer_deadline + timedelta(days=1))
    item.refresh_from_db()
    assert item.status == I.Status.PLANNED and item.method == I.Method.AUCTION
    with pytest.raises(tr.TradeError, match="от 5 до 7"):
        item.method = I.Method.PREEMPTIVE
        item.save()
        tr.send_offer(item, day=timezone.localdate(), price=Decimal(1), installment_years=3)


def _published_lease(demo, *, start=Decimal(120000), purpose=A.Purpose.LAND_LEASE, key="land"):
    today = timezone.localdate()
    auction = tr.create_auction(demo, purpose=purpose, form=A.Form.AUCTION, title="Аренда")
    tr.add_lot(auction, obj=obj(demo, key), start_price=start, lease_years=10, area=Decimal(500))
    publish = today - timedelta(days=40)
    tr.publish(auction, publish_date=publish, applications_from=publish, applications_to=today - timedelta(days=12),
               auction_date=today - timedelta(days=5))
    return auction, auction.lots.get()


def test_auction_rules(demo):
    sale = tr.create_auction(demo, purpose=A.Purpose.SALE, form=A.Form.AUCTION, title="Продажа")
    with pytest.raises(tr.TradeError, match="не включён в утверждённый план"):
        tr.add_lot(sale, obj=obj(demo, "premise"), start_price=Decimal(100))
    with pytest.raises(tr.TradeError, match="уже выставлен"):
        tr.add_lot(sale, obj=obj(demo, "boiler"), start_price=Decimal(100))
    with pytest.raises(tr.TradeError, match="торги по земле"):
        tr.add_lot(sale, obj=obj(demo, "land"), start_price=Decimal(100))
    with pytest.raises(tr.TradeError, match="Публичное предложение"):
        tr.create_auction(demo, purpose=A.Purpose.LEASE, form=A.Form.PUBLIC_OFFER, title="x")
    lease = tr.create_auction(demo, purpose=A.Purpose.LAND_LEASE, form=A.Form.AUCTION, title="Аренда")
    with pytest.raises(tr.TradeError, match="срок договора"):
        tr.add_lot(lease, obj=obj(demo, "land"), start_price=Decimal(100))
    tr.add_lot(lease, obj=obj(demo, "land"), start_price=Decimal(100), lease_years=3)
    today = timezone.localdate()
    with pytest.raises(tr.TradeError, match="не менее 30 дней"):
        tr.publish(lease, publish_date=today, applications_from=today, applications_to=today + timedelta(days=10),
                   auction_date=today + timedelta(days=20))


def test_lease_auction_full_cycle_creates_contract(demo):
    auction, lot = _published_lease(demo)
    a_jsc = tr.register_application(lot, applicant=jsc(demo), day=auction.applications_from, deposit_paid_at=auction.applications_from)
    a_ten = tr.register_application(lot, applicant=tenant(demo), day=auction.applications_from, deposit_paid_at=auction.applications_from)
    a_late = tr.register_application(lot, applicant=school(demo), day=auction.applications_to)
    with pytest.raises(tr.TradeError, match="Заявки принимаются"):
        tr.register_application(lot, applicant=subject(demo, "2310900002"), day=auction.applications_to + timedelta(days=1))
    stats = tr.review(auction, day=auction.applications_to + timedelta(days=1))
    assert stats == {"admitted": 2, "rejected": 1, "failed_lots": 0}
    a_late.refresh_from_db()
    assert a_late.status == App.Status.REJECTED
    with pytest.raises(tr.TradeError, match="плюс шаг"):
        tr.record_result(lot, winner=a_jsc, price=Decimal(120000), day=auction.auction_date)
    tr.record_result(lot, winner=a_jsc, price=Decimal(150000), day=auction.auction_date)
    a_ten.refresh_from_db()
    assert a_ten.status == App.Status.PARTICIPANT and a_ten.deposit_return_due == auction.auction_date + timedelta(days=5)
    auction.refresh_from_db()
    assert auction.status == A.Status.COMPLETED
    tr.conclude(lot, day=timezone.localdate())
    lot.refresh_from_db()
    contract = lot.contract
    assert lot.status == L.Status.CONTRACT
    assert contract.tenant == jsc(demo) and contract.kind == LeaseContract.Kind.LEASE_LAND_MO
    assert contract.basis == LeaseContract.Basis.AUCTION and contract.status == LeaseContract.Status.DRAFT
    assert contract.obligations.get().terms.get().params == {"annual_amount": "150000.00"}
    tr.return_deposit(a_ten, day=timezone.localdate())
    with pytest.raises(tr.TradeError, match="засчитывается"):
        tr.return_deposit(App.objects.get(pk=a_jsc.pk), day=timezone.localdate())


def test_single_participant_and_failed_lot(demo):
    auction, lot = _published_lease(demo)
    only = tr.register_application(lot, applicant=jsc(demo), day=auction.applications_from, deposit_paid_at=auction.applications_from)
    tr.review(auction, day=auction.applications_to + timedelta(days=1))
    with pytest.raises(tr.TradeError, match="по начальной цене"):
        tr.record_result(lot, winner=only, price=Decimal(130000), day=auction.auction_date)
    tr.record_result(lot, winner=only, price=lot.start_price, day=auction.auction_date)
    assert AuctionLot.objects.get(pk=lot.pk).status == L.Status.SOLD

    empty, empty_lot = _published_lease(demo, purpose=A.Purpose.LEASE, key="premise")
    tr.review(empty, day=empty.applications_to + timedelta(days=1))
    empty.refresh_from_db()
    assert empty.status == A.Status.FAILED and AuctionLot.objects.get(pk=empty_lot.pk).status == L.Status.FAILED


def test_sale_auction_excludes_object_and_marks_plan(demo):
    sale = Auction.objects.get(subsystem=demo, purpose=A.Purpose.SALE)
    today = timezone.localdate()
    publish = today - timedelta(days=45)
    tr.publish(sale, publish_date=publish, applications_from=publish, applications_to=today - timedelta(days=10),
               auction_date=today - timedelta(days=3))
    lot = sale.lots.get()
    apps = [tr.register_application(lot, applicant=s, day=publish, deposit_paid_at=publish) for s in (jsc(demo), tenant(demo))]
    tr.review(sale, day=today - timedelta(days=9))
    tr.record_result(lot, winner=apps[1], price=Decimal(7150000), day=sale.auction_date)
    tr.conclude(lot, day=today)
    item = PrivatizationItem.objects.get(object=obj(demo, "boiler"))
    assert item.status == I.Status.SOLD and item.sale_price == Decimal(7150000)
    assert obj(demo, "boiler").status == PropertyObject.Status.EXCLUDED
    report = tr.plan_report(item.plan)
    assert report["sold"] == 1 and report["income"] == Decimal(7150000)


def test_cancel_returns_plan_item(demo):
    sale = Auction.objects.get(subsystem=demo, purpose=A.Purpose.SALE)
    tr.cancel_auction(sale, day=timezone.localdate(), reason="Решение организатора")
    assert PrivatizationItem.objects.get(object=obj(demo, "boiler")).status == I.Status.PLANNED


def test_views_and_documents(client, demo):
    client.force_login(User.objects.get(username="prop_privatization"))
    assert client.get(reverse("property-privatization")).status_code == 200
    plan = PrivatizationPlan.objects.get(subsystem=demo)
    url = reverse("property-privatization-plan", args=[plan.pk])
    resp = client.get(url)
    assert resp.status_code == 200 and "Направлено предложение" in resp.content.decode()
    for export in ("xlsx", "report"):
        assert client.get(url, {"export": export}).status_code == 200
    item = plan.items.get(method=I.Method.PREEMPTIVE)
    assert client.get(url, {"export": "offer", "item": item.pk}).status_code == 200
    lease = Auction.objects.get(subsystem=demo, purpose=A.Purpose.LEASE)
    detail = reverse("property-auction-detail", args=[lease.pk])
    resp = client.get(detail)
    assert resp.status_code == 200 and resp.content.decode().count('data-testid="lot"') == 1
    for export in ("notice", "protocol", "xml"):
        assert client.get(detail, {"export": export}).status_code == 200
    assert b"<noticeNumber>" in client.get(detail, {"export": "xml"}).content
    resp = client.post(reverse("property-auction-create"), {"purpose": "lease", "form": "auction", "title": "Новые",
                                                            "platform": "РТС-тендер"})
    created = Auction.objects.get(title="Новые")
    assert resp.status_code == 302 and created.number.startswith("Т-")
    client.post(reverse("property-auction-detail", args=[created.pk]),
                {"action": "add_lot", "object": obj(demo, "premise").cadastral_number, "start_price": "1000",
                 "step_percent": "5", "deposit_percent": "20", "cutoff_percent": "50", "lease_years": "5"})
    assert created.lots.count() == 1
    assert client.get(reverse("property-auctions"), {"export": "xlsx"}).status_code == 200

    client.force_login(User.objects.get(username="prop_lease"))
    assert client.post(detail, {"action": "review"}).status_code == 403
    client.force_login(User.objects.get(username="prop_registry"))
    assert client.get(reverse("property-auctions")).status_code == 403


@pytest.mark.parametrize("code", ["auction_notice", "auction_protocol", "preemptive_offer", "privatization_report"])
def test_trade_template_samples(demo, code):
    content, context = ta.sample(demo, code)
    assert content[:2] == b"PK" and context

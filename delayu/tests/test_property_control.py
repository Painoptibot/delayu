from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import ControlEvent, ControlViolation, PropertyObject, Subsystem
from delayu.services import property_control as ctl
from delayu.services import property_template_admin as ta
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
E, V = ControlEvent, ControlViolation


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def obj(demo, key):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=f"demo-{key}")


def test_demo_events(demo):
    events = {e.address: e for e in E.objects.filter(subsystem=demo)}
    raid = events["г. Краснодар, ул. Заводская, 9"]
    assert raid.status == E.Status.ACT and raid.result == E.Result.VIOLATIONS
    assert raid.erknm_number.startswith("2326")
    assert raid.violations.get().status == V.Status.PRESCRIBED
    clean = E.objects.get(subsystem=demo, act_number="ПИ-14")
    assert clean.status == E.Status.CLOSED and clean.result == E.Result.CLEAN and not clean.erknm_number


def test_event_rules(demo):
    today = timezone.localdate()
    base = {"scope": E.Scope.LAND, "subject": None, "date_from": today, "date_to": today}
    with pytest.raises(ctl.ControlError, match="Укажите объект"):
        ctl.create_event(demo, kind=E.Kind.INSPECTION, **base)
    with pytest.raises(ctl.ControlError, match="не более 1"):
        ctl.create_event(demo, kind=E.Kind.INSPECTION, address="x", **{**base, "date_to": today + timedelta(days=2)})
    with pytest.raises(ctl.ControlError, match="контролю имущества"):
        ctl.create_event(demo, kind=E.Kind.USE_CHECK, address="x", **base)
    event = ctl.create_event(demo, kind=E.Kind.DOCUMENTARY, object=obj(demo, "land"), **base)
    assert event.cadastral_number == obj(demo, "land").cadastral_number and event.erknm_number
    with pytest.raises(ctl.ControlError, match="при проведении"):
        ctl.add_violation(event, kind=V.Kind.OTHER, description="x")


def test_full_cycle_with_overdue_and_close(demo):
    today = timezone.localdate()
    event = ctl.create_event(demo, scope=E.Scope.PROPERTY, kind=E.Kind.USE_CHECK, object=obj(demo, "premise"),
                             date_from=today - timedelta(days=30), date_to=today - timedelta(days=28))
    ctl.start(event, day=event.date_from)
    first = ctl.add_violation(event, kind=V.Kind.SUBLEASE, description="Субаренда без согласия")
    second = ctl.add_violation(event, kind=V.Kind.RECONSTRUCTION, description="Перепланировка", area=Decimal(12))
    ctl.record_act(event, number="А-1", day=event.date_to, findings="Нарушения")
    assert event.status == E.Status.ACT
    with pytest.raises(ctl.ControlError, match="позже даты"):
        ctl.prescribe(first, number="П-1", day=event.date_to, deadline=event.date_to)
    ctl.prescribe(first, number="П-1", day=event.date_to, deadline=today - timedelta(days=1))
    assert list(ctl.overdue_violations(demo).filter(event=event)) == [first]
    with pytest.raises(ctl.ControlError, match="неустранённые"):
        ctl.close(event, day=today)
    ctl.fix(first, day=today, note="Договор субаренды расторгнут")
    ctl.refer(second, to="Госжилинспекция края", day=today)
    ctl.close(event, day=today)
    event.refresh_from_db()
    assert event.status == E.Status.CLOSED
    titles = [log.title for log in ctl.cw.history(event)]
    assert "Нарушение устранено с просрочкой" in titles and titles[-1] == "Мероприятие завершено"


def test_warning(demo):
    event = ctl.create_event(demo, scope=E.Scope.LAND, kind=E.Kind.WARNING, cadastral_number="23:43:0000009:1",
                             date_from=date(2026, 11, 1), date_to=date(2026, 11, 1))
    with pytest.raises(ctl.ControlError, match="объявляется"):
        ctl.start(event, day=date(2026, 11, 1))
    ctl.announce_warning(event, day=date(2026, 11, 2), text="О недопустимости самовольного занятия")
    assert event.status == E.Status.CLOSED


def test_views_and_documents(client, demo):
    client.force_login(User.objects.get(username="prop_land"))
    resp = client.get(reverse("property-control"))
    assert resp.status_code == 200 and resp.context["summary"]["open_violations"] == 1
    assert client.get(reverse("property-control"), {"filter": "planned", "year": "2026", "export": "xlsx"}).status_code == 200
    raid = E.objects.get(subsystem=demo, act_number="ВО-112")
    url = reverse("property-control-detail", args=[raid.pk])
    assert client.get(url).status_code == 200
    for export in ("act", "prescription"):
        assert client.get(url, {"export": export}).status_code == 200
    resp = client.post(reverse("property-control-create"), {
        "scope": "land", "kind": "raid", "basis": "Задание", "object": obj(demo, "land").reg_number,
        "date_from": "2026-11-12", "date_to": "2026-11-13",
    })
    created = E.objects.exclude(pk__in=[raid.pk]).filter(kind=E.Kind.RAID).get()
    assert resp.status_code == 302 and created.number.startswith("К-2026-")
    client.post(reverse("property-control-detail", args=[created.pk]), {"action": "start", "day": "2026-11-12"})
    client.post(reverse("property-control-detail", args=[created.pk]),
                {"action": "violation", "kind": "non_use", "description": "Участок не используется"})
    assert created.violations.count() == 1

    client.force_login(User.objects.get(username="prop_registry"))
    assert client.get(url).status_code == 200
    assert client.post(url, {"action": "fix", "violation": raid.violations.get().pk}).status_code == 403
    client.force_login(User.objects.get(username="prop_lease"))
    assert client.post(url, {"action": "close"}).status_code == 403


@pytest.mark.parametrize("code", ["control_act", "control_prescription"])
def test_control_template_samples(demo, code):
    content, context = ta.sample(demo, code)
    assert content[:2] == b"PK" and context

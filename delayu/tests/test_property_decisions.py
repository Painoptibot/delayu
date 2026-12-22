from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import (
    PropertyBasisDocument,
    PropertyDecision,
    PropertyDisposal,
    PropertyLegalState,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    Subsystem,
)
from delayu.services import property_decisions as dec
from delayu.services import property_template_admin as ta
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
K = PropertyDecision.Kind
S = PropertyDecision.Status


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def obj(demo, key):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=f"demo-{key}")


def subject(demo, inn):
    return PropertySubject.objects.get(subsystem=demo, inn=inn)


def signed(demo, kind, items, *, recipient=None, act_date=None):
    d = dec.create(demo, kind=kind, title="Тест", recipient=recipient)
    for item in items:
        dec.add_item(d, obj=item)
    dec.submit(d)
    return dec.sign(d, act_number="1-р", act_date=act_date or timezone.localdate() - timedelta(days=1))


def test_demo_decisions(demo):
    by_kind = {d.kind: d for d in PropertyDecision.objects.filter(subsystem=demo)}
    assert by_kind[K.SMP_INCLUDE].status == S.EXECUTED
    assert by_kind[K.WITHDRAW].status == S.SIGNED
    assert by_kind[K.LAND_SCHEME].status == S.DRAFT
    premise = obj(demo, "premise")
    state = premise.legal_states.get(kind=PropertyLegalState.Kind.SMP_LIST)
    assert state.date_from == date(2026, 10, 1)
    assert state.basis.number == "1452-р"


def test_assign_operative_moves_object_out_of_treasury(demo):
    premise, school = obj(demo, "premise"), subject(demo, "2310900001")
    assert premise.in_treasury
    d = signed(demo, K.ASSIGN_OPERATIVE, [premise], recipient=school)
    day = timezone.localdate()
    dec.execute(d, day=day)
    premise.refresh_from_db()
    assert premise.holder == school and not premise.in_treasury
    right = premise.rights.get(kind=PropertyRight.Kind.OPERATIVE)
    assert right.holder == school and right.date_from == day and right.basis == d.basis
    assert d.basis.kind == PropertyBasisDocument.Kind.ORDER
    assert premise.versions.filter(valid_from=day).exists()
    item = d.items.get()
    assert item.executed and "оперативное управление" in item.result
    d.refresh_from_db()
    assert d.status == S.EXECUTED and d.effective_date == day


def test_withdraw_closes_rights_and_includes_in_treasury(demo):
    school_building = obj(demo, "school")
    d = signed(demo, K.WITHDRAW, [school_building])
    day = timezone.localdate()
    dec.execute(d, day=day)
    school_building.refresh_from_db()
    assert school_building.in_treasury and school_building.holder is None
    right = school_building.rights.get(kind=PropertyRight.Kind.OPERATIVE)
    assert right.date_to == day and right.termination_basis == d.basis


def test_write_off_excludes_object(demo):
    bus = obj(demo, "bus")
    d = signed(demo, K.WRITE_OFF, [bus])
    dec.execute(d, day=timezone.localdate())
    bus.refresh_from_db()
    assert bus.status == PropertyObject.Status.EXCLUDED
    assert bus.disposal.kind == PropertyDisposal.Kind.WRITE_OFF and bus.disposal.basis == d.basis


def test_land_kind_requires_land_and_permitted_use_changes_purpose(demo):
    d = dec.create(demo, kind=K.LAND_PERMITTED_USE, title="ВРИ")
    with pytest.raises(dec.DecisionError, match="земельный участок"):
        dec.add_item(d, obj=obj(demo, "premise"), new_value="Магазины")
    with pytest.raises(dec.DecisionError, match="вид разрешённого"):
        dec.add_item(d, obj=obj(demo, "land"))
    dec.add_item(d, obj=obj(demo, "land"), new_value="Образование и просвещение (3.5)")
    dec.submit(d)
    dec.sign(d, act_number="2-п", act_date=timezone.localdate())
    dec.execute(d, day=timezone.localdate())
    land = obj(demo, "land")
    assert land.purpose == "Образование и просвещение (3.5)"


def test_workflow_guards(demo):
    d = dec.create(demo, kind=K.ASSIGN_ECONOMIC, title="Без состава")
    with pytest.raises(dec.DecisionError, match="получателя"):
        dec.submit(d)
    d.recipient = subject(demo, "2310900002")
    d.save()
    with pytest.raises(dec.DecisionError, match="нет ни одного объекта"):
        dec.submit(d)
    dec.add_item(d, obj=obj(demo, "light"))
    with pytest.raises(dec.DecisionError, match="уже включён"):
        dec.add_item(d, obj=obj(demo, "light"))
    with pytest.raises(dec.DecisionError, match="только подписанное"):
        dec.execute(d, day=timezone.localdate())
    dec.submit(d)
    with pytest.raises(dec.DecisionError, match="в будущем"):
        dec.sign(d, act_number="3-р", act_date=timezone.localdate() + timedelta(days=1))
    dec.sign(d, act_number="3-р", act_date=timezone.localdate())
    with pytest.raises(dec.DecisionError, match="раньше даты акта"):
        dec.execute(d, day=timezone.localdate() - timedelta(days=1))
    with pytest.raises(dec.DecisionError, match="Состав меняется"):
        dec.add_item(d, obj=obj(demo, "land"))
    with pytest.raises(dec.DecisionError, match="причину"):
        dec.cancel(d)
    dec.cancel(d, note="Отозвано заявителем")
    assert d.status == S.CANCELLED


def test_execute_is_all_or_nothing(demo):
    premise, bus = obj(demo, "premise"), obj(demo, "bus")
    d = signed(demo, K.WRITE_OFF, [premise, bus])
    other = signed(demo, K.WRITE_OFF, [bus])
    dec.execute(other, day=timezone.localdate())
    # гейт предисполнения (precheck_decision) блокирует решение до изменения реестра
    with pytest.raises(dec.DecisionError, match="исключён"):
        dec.execute(d, day=timezone.localdate())
    premise.refresh_from_db()
    assert premise.status == PropertyObject.Status.ACTIVE
    assert not d.items.filter(executed=True).exists()


def test_views_and_permissions(client, demo):
    client.force_login(User.objects.get(username="prop_registry"))
    resp = client.get(reverse("property-decisions"))
    assert resp.status_code == 200 and "Решения по имуществу" in resp.content.decode()
    resp = client.post(reverse("property-decision-create"), {
        "kind": K.WRITE_OFF, "act_kind": "order", "title": "О списании автобуса", "issuer": "Администрация",
    })
    d = PropertyDecision.objects.get(title="О списании автобуса")
    assert resp.status_code == 302 and d.number.startswith("Р-")
    for demo_decision in PropertyDecision.objects.filter(subsystem=demo).exclude(pk=d.pk):
        assert client.get(reverse("property-decision-detail", args=[demo_decision.pk])).status_code == 200
    url = reverse("property-decision-detail", args=[d.pk])
    client.post(url, {"action": "add_item", "object": obj(demo, "bus").reg_number})
    assert d.items.count() == 1
    client.post(url, {"action": "submit"})
    client.post(url, {"action": "sign", "act_number": "77-р", "act_date": timezone.localdate().isoformat()})
    resp = client.post(url, {"action": "execute", "day": timezone.localdate().isoformat()})
    d.refresh_from_db()
    assert d.status == S.EXECUTED
    resp = client.post(url, {"action": "document"})
    assert resp.status_code == 200 and ".docx" in resp["Content-Disposition"]
    assert client.get(reverse("property-decisions") + "?export=xlsx").status_code == 200

    client.force_login(User.objects.get(username="prop_enterprises"))
    withdraw = PropertyDecision.objects.get(subsystem=demo, kind=K.WITHDRAW)
    resp = client.post(reverse("property-decision-detail", args=[withdraw.pk]),
                       {"action": "execute", "day": timezone.localdate().isoformat()})
    assert resp.status_code == 403
    client.force_login(User.objects.get(username="prop_viewer"))
    assert client.get(url).status_code == 200
    assert client.post(url, {"action": "submit"}).status_code == 403
    client.force_login(User.objects.get(username="prop_holder"))
    assert client.get(reverse("property-decisions")).status_code == 403


def test_decision_template_sample(demo):
    content, context = ta.sample(demo, "decision_act")
    assert content[:2] == b"PK" and context["items"]

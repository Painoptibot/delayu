from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import PropertyAppeal, PropertyDecision, PropertyObject, Subsystem
from delayu.services import property_appeals as ap
from delayu.services import property_template_admin as ta
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
A = PropertyAppeal


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def test_demo_appeals(demo):
    extract = A.objects.get(subsystem=demo, kind=A.Kind.EXTRACT)
    assert extract.status == A.Status.ANSWERED and extract.extract and extract.answer_document
    assert extract.deadline == extract.received_at + timedelta(days=10)
    scheme = A.objects.get(subsystem=demo, kind=A.Kind.SCHEME)
    assert scheme.status == A.Status.IN_WORK and scheme.epgu_status == "Заявление принято к рассмотрению"
    assert A.objects.get(subsystem=demo, kind=A.Kind.AGRI_NOTICE).is_overdue
    assert ap.summary(demo)["overdue"] >= 1


def test_register_rules_and_suspend(demo):
    today = timezone.localdate()
    with pytest.raises(ap.AppealError, match="заявителя"):
        ap.register(demo, kind=A.Kind.OTHER, summary="x")
    appeal = ap.register(demo, kind=A.Kind.LAND, applicant_name="Иванов", summary="Предоставить ЗУ")
    assert appeal.deadline == today + timedelta(days=20) and appeal.number.startswith(f"О-{today.year}-")
    with pytest.raises(ap.AppealError, match="до 30 дней"):
        ap.suspend(appeal, until=today + timedelta(days=45), reason="Запрос документов")
    with pytest.raises(ap.AppealError, match="основание"):
        ap.suspend(appeal, until=today + timedelta(days=10), reason="")
    ap.suspend(appeal, until=today + timedelta(days=10), reason="Запрос документов")
    assert appeal.deadline == today + timedelta(days=30)
    ap.resume(appeal)
    with pytest.raises(ap.AppealError, match="выписки укажите объект"):
        ap.answer(appeal, text="Ответ", day=today, with_extract=True)
    ap.answer(appeal, text="Отказ: участок предоставлен иному лицу", day=today, refuse=True)
    assert appeal.status == A.Status.REFUSED and appeal.answer_document
    with pytest.raises(ap.AppealError, match="уже завершено"):
        ap.withdraw(appeal)


def test_epgu_status_and_decision(demo):
    appeal = ap.epgu_inbox(demo, kind=A.Kind.PRELIMINARY, applicant_name="Козлов", summary="Согласовать",
                           cadastral_number="23:43:0000011")
    assert appeal.channel == A.Channel.EPGU and appeal.epgu_number and appeal.epgu_status == "Заявление зарегистрировано"
    decision = ap.to_decision(appeal)
    appeal.refresh_from_db()
    assert decision.kind == PropertyDecision.Kind.LAND_PRELIMINARY and appeal.decision == decision
    assert appeal.status == A.Status.IN_WORK and decision.items.get().cadastral_number == "23:43:0000011"
    with pytest.raises(ap.AppealError, match="уже создан"):
        ap.to_decision(appeal)
    ap.withdraw(appeal, note="Заявление об отзыве")
    assert appeal.epgu_status == "Заявление отозвано"
    titles = [log.title for log in ap.cw.history(appeal)]
    assert titles.count("Статус передан на ЕПГУ: Заявление отозвано") == 1


def test_views(client, demo):
    client.force_login(User.objects.get(username="prop_land"))
    resp = client.get(reverse("property-appeals"))
    assert resp.status_code == 200 and resp.context["summary"]["epgu"] == 1
    assert client.get(reverse("property-appeals"), {"filter": "overdue", "export": "xlsx"}).status_code == 200
    extract = A.objects.get(subsystem=demo, kind=A.Kind.EXTRACT)
    url = reverse("property-appeal-detail", args=[extract.pk])
    assert client.get(url).status_code == 200
    for export in ("answer", "extract"):
        assert client.get(url, {"export": export}).status_code == 200
    premise = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")
    resp = client.post(reverse("property-appeal-create"), {
        "channel": "paper", "kind": "rights_info", "received_at": "2026-11-12", "applicant_name": "Банк",
        "object": premise.reg_number, "summary": "Запрос сведений",
    })
    created = A.objects.get(subsystem=demo, kind=A.Kind.RIGHTS_INFO)
    assert resp.status_code == 302 and created.object == premise
    detail = reverse("property-appeal-detail", args=[created.pk])
    client.post(detail, {"action": "take"})
    client.post(detail, {"action": "answer", "text": "Сведения направлены", "day": "2026-11-12", "extract": "1"})
    created.refresh_from_db()
    assert created.status == A.Status.ANSWERED and created.extract
    resp = client.post(reverse("property-appeals"), {"kind": "scheme", "applicant_name": "Иванов"})
    assert resp.status_code == 302 and A.objects.filter(subsystem=demo, channel=A.Channel.EPGU).count() == 2

    client.force_login(User.objects.get(username="prop_viewer"))
    assert client.get(reverse("property-appeals")).status_code == 403
    client.force_login(User.objects.get(username="prop_privatization"))
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "take"}).status_code == 403


def test_answer_template_sample(demo):
    content, context = ta.sample(demo, "appeal_answer")
    assert content[:2] == b"PK" and context["appeal"]["number"]

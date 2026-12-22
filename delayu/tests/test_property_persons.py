import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import PropertyExchange, PropertySubject, Subsystem
from delayu.services import property_persons as pp
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
S = PropertyExchange.Service


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def person(demo):
    return PropertySubject.objects.create(subsystem=demo, kind=PropertySubject.Kind.PERSON, name="Умершева Анна Петровна",
                                          inn="231000000027", postal_address="г. Краснодар, ул. Тихая, 1")


def test_snils_checksum():
    assert pp.snils_checksum("112233445") == "95"
    assert pp.format_snils("11223344595") == "112-233-445 95"


def test_person_services(demo, person):
    zags = pp.request(person, S.ZAGS_DEATH)
    assert zags.status == PropertyExchange.Status.ANSWERED and zags.result["found"]
    assert pp.death_of(person) is not None
    snils = pp.request(person, S.SFR_SNILS)
    assert snils.diff and snils.result["snils"].count("-") == 2
    pp.apply_snils(snils, user=None)
    person.refresh_from_db()
    assert person.snils == snils.result["snils"]
    with pytest.raises(pp.PersonsError, match="Вносить нечего"):
        pp.apply_snils(snils, user=None)
    with pytest.raises(pp.PersonsError, match="10 цифр"):
        pp.request(person, S.MVD_PASSPORT, passport="12 34")
    mvd = pp.request(person, S.MVD_PASSPORT, passport="0312 456789")
    assert mvd.key == "0312456789" and "valid" in mvd.result
    mail = pp.request(person, S.GOSPOCHTA, document_title="Уведомление")
    assert mail.status == PropertyExchange.Status.ANSWERED and mail.result["track"].startswith("80")


def test_legal_entity_limits_and_rights(demo):
    school = PropertySubject.objects.get(subsystem=demo, inn="2310900001")
    with pytest.raises(pp.PersonsError, match="только по физическому лицу"):
        pp.request(school, S.ZAGS_DEATH)
    rights = pp.request(school, S.EGRN_RIGHTS)
    assert rights.result["rights"] and all(r["in_registry"] for r in rights.result["rights"])


def test_views(client, demo, person):
    client.force_login(User.objects.get(username="prop_registry"))
    assert client.get(reverse("property-subject-detail", args=[person.pk])).context["can_persons"]
    resp = client.post(reverse("property-person-request", args=[person.pk]), {"service": "sfr_snils"})
    exchange = PropertyExchange.objects.get(subject=person, service=S.SFR_SNILS)
    assert resp.status_code == 302 and resp.url == reverse("property-integration", args=[exchange.pk])
    detail = reverse("property-integration", args=[exchange.pk])
    assert client.get(detail).status_code == 200
    client.post(detail, {"action": "apply"})
    exchange.refresh_from_db()
    assert exchange.status == PropertyExchange.Status.APPLIED

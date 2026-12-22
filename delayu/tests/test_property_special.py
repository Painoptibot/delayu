from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from delayu.models import (
    LargeFamily,
    PropertyLegalState,
    PropertyObject,
    SpecialCase,
    Subsystem,
    TaxListImport,
)
from delayu.services import property_families as pf
from delayu.services import property_special as ps
from delayu.services import property_taxlist as tl
from delayu.services.property_objects import include_object
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
C, F = SpecialCase, LargeFamily


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def _plot(demo, cad="23:43:0000020:15"):
    return include_object(demo, kind=PropertyObject.Kind.LAND,
                          fields={"name": "Земельный участок для ИЖС", "cadastral_number": cad, "in_treasury": True,
                                  "area": Decimal(1000), "address": "г. Краснодар, пос. Демонстрационный"},
                          attrs={}, included_at=date(2026, 1, 15))


def test_demo_special_and_families(demo):
    ownerless = C.objects.get(subsystem=demo, kind=C.Kind.OWNERLESS)
    assert ownerless.status == C.Status.ACCOUNTED and ownerless in ps.due_claims(demo)
    escheat = C.objects.get(subsystem=demo, kind=C.Kind.ESCHEAT)
    assert escheat.status == C.Status.INHERITANCE and ps.certificate_allowed_from(escheat) == date(2026, 6, 20)
    assert C.objects.get(subsystem=demo, kind=C.Kind.MOVABLE).object_kind == C.ObjectKind.VEHICLE
    assert list(F.objects.filter(subsystem=demo).values_list("queue_number", flat=True)) == [1, 2, 3, 4]


def test_ownerless_to_treasury(demo):
    with pytest.raises(ps.SpecialError, match="недвижимая"):
        ps.open_case(demo, kind=C.Kind.OWNERLESS, object_kind=C.ObjectKind.VEHICLE, name="Авто")
    case = ps.open_case(demo, kind=C.Kind.OWNERLESS, object_kind=C.ObjectKind.STRUCTURE, linear=True,
                        name="Водопровод", cadastral_number="23:43:0000030:1", identified_at=date(2026, 1, 10))
    with pytest.raises(ps.SpecialError, match="уже ведётся"):
        ps.open_case(demo, kind=C.Kind.OWNERLESS, object_kind=C.ObjectKind.STRUCTURE, name="x",
                     cadastral_number="23:43:0000030:1")
    with pytest.raises(ps.SpecialError, match="на учёт"):
        ps.file_claim(case, day=date(2026, 2, 1), court="Октябрьский районный суд")
    ps.account(case, day=date(2026, 2, 1), number="23-50/1")
    assert ps.claim_allowed_from(case) == date(2026, 5, 1)
    with pytest.raises(ps.SpecialError, match="не ранее 01.05.2026"):
        ps.file_claim(case, day=date(2026, 4, 30), court="Октябрьский районный суд")
    ps.file_claim(case, day=date(2026, 5, 4), court="Октябрьский районный суд", court_case="2-100/2026")
    with pytest.raises(ps.SpecialError, match="раньше заявления"):
        ps.court_decision(case, day=date(2026, 5, 1))
    ps.court_decision(case, day=date(2026, 7, 1))
    with pytest.raises(ps.SpecialError, match="регистрации права"):
        ps.include(case, day=date(2026, 7, 20))
    obj = ps.include(case, day=date(2026, 7, 20), right_number="23:43:0000030:1-23/050/2026-2")
    assert obj.in_treasury and obj.cadastral_number == "23:43:0000030:1" and case.status == C.Status.INCLUDED
    with pytest.raises(ps.SpecialError, match="уже в реестре"):
        ps.open_case(demo, kind=C.Kind.OWNERLESS, object_kind=C.ObjectKind.STRUCTURE, name="x",
                     cadastral_number="23:43:0000030:1")


def test_escheat_certificate_term(demo):
    case = C.objects.get(subsystem=demo, kind=C.Kind.ESCHEAT)
    with pytest.raises(ps.SpecialError, match="не ранее 20.06.2026"):
        ps.certificate(case, number="23АА0001", day=date(2026, 6, 1))
    ps.certificate(case, number="23АА0001", day=date(2026, 6, 25))
    obj = ps.include(case, day=date(2026, 7, 1), right_number="23:43:0000012:1209-23/050/2026-1")
    assert obj.kind == PropertyObject.Kind.PREMISE and obj.area == Decimal("38.6")
    with pytest.raises(ps.SpecialError, match="наследодателя"):
        ps.open_case(demo, kind=C.Kind.ESCHEAT, object_kind=C.ObjectKind.PREMISE, name="x")


def test_special_screens(demo, client):
    client.force_login(User.objects.get(username="prop_registry"))
    resp = client.get(reverse("property-special"))
    assert resp.status_code == 200 and resp.context["summary"]["due_claims"] == 1
    assert client.get(reverse("property-special"), {"export": "xlsx"}).status_code == 200
    movable = C.objects.get(subsystem=demo, kind=C.Kind.MOVABLE)
    url = reverse("property-special-detail", args=[movable.pk])
    assert client.get(url).status_code == 200
    resp = client.post(url, {"action": "claim", "day": timezone.localdate().isoformat(), "court": "Мировой судья"})
    assert resp.status_code == 302
    movable.refresh_from_db()
    assert movable.status == C.Status.COURT
    resp = client.post(reverse("property-special-create"), {
        "kind": C.Kind.OWNERLESS, "object_kind": C.ObjectKind.LAND, "name": "Участок под гаражом",
        "address": "г. Краснодар", "identified_at": "2026-11-01", "source": "Рейд",
    })
    assert resp.status_code == 302 and C.objects.filter(name="Участок под гаражом").exists()


def test_families_queue_offer_allot(demo):
    with pytest.raises(pf.FamilyError, match="3 и более"):
        pf.register(demo, applicant="Иванов", children=2, applied_at=date(2026, 1, 1))
    with pytest.raises(pf.FamilyError, match="СНИЛС"):
        pf.register(demo, applicant="Дубль", snils="112-233-445 95", children=3, applied_at=date(2026, 1, 1))
    plot = _plot(demo)
    first, second = F.objects.filter(subsystem=demo, purpose=F.Purpose.IZHS).order_by("queue_number")[:2]
    with pytest.raises(pf.FamilyError, match="свободный фонд"):
        pf.offer(first, plot, day=date(2026, 2, 1))
    pf.add_to_fund(plot, day=date(2026, 2, 1))
    with pytest.raises(pf.FamilyError, match="уже в фонде"):
        pf.add_to_fund(plot, day=date(2026, 2, 1))
    with pytest.raises(pf.FamilyError, match="№ 1"):
        pf.offer(second, plot, day=date(2026, 2, 2))
    proposal = pf.offer(first, plot, day=date(2026, 2, 2))
    assert proposal.answer_due == date(2026, 3, 4) and not pf.fund(demo, date(2026, 2, 3)).exists()
    pf.answer(proposal, accepted=False, day=date(2026, 2, 10))
    first.refresh_from_db()
    assert first.status == F.Status.QUEUED and pf.fund(demo, date(2026, 2, 11)).filter(pk=plot.pk).exists()
    late = pf.offer(first, plot, day=date(2026, 3, 1))
    pf.answer(late, accepted=True, day=date(2026, 4, 15))
    assert late.result == late.Result.EXPIRED
    again = pf.offer(first, plot, day=date(2026, 5, 1))
    pf.answer(again, accepted=True, day=date(2026, 5, 10))
    with pytest.raises(pf.FamilyError, match="постановления"):
        pf.allot(again, day=date(2026, 5, 20), act_number="")
    family = pf.allot(again, day=date(2026, 5, 20), act_number="1234")
    plot.refresh_from_db()
    assert family.status == F.Status.ALLOTTED and family.plot == plot and plot.status != PropertyObject.Status.ACTIVE
    assert pf.next_in_queue(demo, F.Purpose.IZHS) == second
    pf.choose_payment(second, amount=Decimal(250000), day=date(2026, 6, 1))
    with pytest.raises(pf.FamilyError, match="уже снята"):
        pf.remove(second, reason="Переезд", day=date(2026, 6, 2))


def test_families_screens(demo, client):
    client.force_login(User.objects.get(username="prop_land"))
    resp = client.get(reverse("property-families"))
    assert resp.status_code == 200 and len(resp.context["families"]) == 4
    assert client.get(reverse("property-families"), {"export": "xlsx"}).status_code == 200
    plot = _plot(demo)
    resp = client.post(reverse("property-families"), {"plot": plot.reg_number})
    assert resp.status_code == 302
    assert PropertyLegalState.objects.filter(object=plot, kind=PropertyLegalState.Kind.LARGE_FAMILIES).exists()
    first = F.objects.get(subsystem=demo, queue_number=1)
    url = reverse("property-family-detail", args=[first.pk])
    assert client.get(url).status_code == 200
    client.post(url, {"action": "offer", "plot": plot.reg_number, "day": timezone.localdate().isoformat()})
    first.refresh_from_db()
    assert first.status == F.Status.OFFERED
    resp = client.post(reverse("property-family-create"), {
        "applicant": "Новая Семья", "children": 3, "purpose": F.Purpose.LPH, "applied_at": "2026-11-02"})
    assert resp.status_code == 302 and F.objects.get(applicant="Новая Семья").queue_number == 5


def test_tax_list(demo, client):
    obj = PropertyObject.objects.filter(subsystem=demo, status=PropertyObject.Status.ACTIVE).exclude(
        cadastral_number="").first()
    content = ("№;Кадастровый номер;Адрес\n"
               f"1;{obj.cadastral_number};г. Краснодар, ул. Красная, 1\n"
               "2;23:43:0999999:77;г. Краснодар, ул. Северная, 10\n"
               "3;нет номера;—\n").encode("utf-8-sig")
    with pytest.raises(tl.TaxListError, match="ни одного"):
        tl.load(demo, year=2027, act="", content=b"a;b\n1;2\n", filename="x.csv")
    source = tl.load(demo, year=2027, act="Приказ № 1", content=content, filename="list.csv")
    assert (source.total, source.matched) == (2, 1)
    assert source.entries.get(row=2).address == "г. Краснодар, ул. Северная, 10"
    replaced = tl.load(demo, year=2027, act="Приказ № 2", content=content, filename="list.csv")
    assert list(TaxListImport.objects.filter(subsystem=demo, year=2027)) == [replaced]
    assert tl.report_xlsx(replaced)[:2] == b"PK"

    client.force_login(User.objects.get(username="prop_finance"))
    upload = SimpleUploadedFile("list.csv", content, content_type="text/csv")
    resp = client.post(reverse("property-taxlist"), {"year": "2028", "act": "Приказ", "file": upload})
    assert resp.status_code == 302
    current = TaxListImport.objects.get(subsystem=demo, year=2028)
    resp = client.get(reverse("property-taxlist"), {"show": current.pk})
    assert resp.status_code == 200 and [e.object_id for e in resp.context["matched"]] == [obj.pk]
    assert client.get(reverse("property-taxlist"), {"export": current.pk}).status_code == 200

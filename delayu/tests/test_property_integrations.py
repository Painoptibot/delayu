import io
import zipfile
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.db.models import F
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from lxml import etree

from delayu.models import (
    Claim,
    DocumentFile,
    FinancialObligation,
    GarImport,
    GarObject,
    LeaseContract,
    MailTransportConfig,
    Payment,
    PaymentImport,
    PropertyAccrual,
    PropertyBasisDocument,
    PropertyExchange,
    PropertyObject,
    PropertySubject,
    PropertyValue,
    Subsystem,
)
from delayu.services import property_egrn as egrn
from delayu.services import property_egrul as egrul
from delayu.services import property_gar as gar
from delayu.services import property_gisgmp as gmp
from delayu.services import property_mail as pmail
from delayu.services import property_smev as smev
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
Ex = PropertyExchange


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def no_2fa(monkeypatch):
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda *a, **k: False)


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def user(username):
    return User.objects.get(username=username)


def obj(demo, legacy_id="demo-premise"):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=legacy_id)


def configure(demo, **fields):
    cfg = smev.settings_for(demo)
    for key, value in fields.items():
        setattr(cfg, key, value)
    cfg.save()
    return cfg


# --- УИН и плательщик ---------------------------------------------------------------------------------

def test_uin_check_digit_and_urn():
    uin = gmp.make_uin("0A1B2C", 123)
    assert len(uin) == 20 and uin.isdigit()
    assert uin.startswith(f"{0x0A1B2C:08d}")
    assert gmp.valid_uin(uin)
    broken = uin[:-1] + str((int(uin[-1]) + 1) % 10)
    assert not gmp.valid_uin(broken)
    assert not gmp.valid_uin(uin[:-1])
    assert gmp.check_digit("1" * 19) in "0123456789"
    with pytest.raises(gmp.GisGmpError):
        gmp.urn_digits("XYZ")


def test_payer_identifier_by_kind():
    S = PropertySubject
    legal = S(kind=S.Kind.LEGAL, name="ООО «Тест»", inn="2310900003", kpp="231001001")
    assert gmp.payer_identifier(legal) == "22310900003231001001"
    assert gmp.payer_inn("22310900003231001001") == ("2310900003", "231001001")
    ip = S(kind=S.Kind.ENTREPRENEUR, name="ИП Тест", inn="231000000019")
    assert gmp.payer_identifier(ip) == "4231000000019"
    assert gmp.payer_inn("4231000000019") == ("231000000019", "")
    person = S(kind=S.Kind.PERSON, name="Тест", identity_document="03 12 345678")
    assert gmp.payer_identifier(person).endswith("0312345678")
    with pytest.raises(gmp.GisGmpError):
        gmp.payer_identifier(S(kind=S.Kind.LEGAL, name="Без КПП", inn="2310900003"))


# --- конверт СМЭВ и транспорты -----------------------------------------------------------------------

def test_envelope_and_reply_roundtrip(demo):
    cfg = configure(demo, mnemonic="DELAYU_TEST")
    content = egrn.build_request(demo, "23:43:0000002:3003")
    xml = smev.envelope(cfg, "id-1", content)
    assert "DELAYU_TEST" in xml and "23:43:0000002:3003" in xml and "testMessage" in xml
    reply = smev.parse_reply(smev.response_envelope("id-1", code="ERR", description="Нет сведений"))
    assert reply.reply_to == "id-1" and reply.content is None and reply.code == "ERR"
    with pytest.raises(smev.SmevError):
        smev.parse_reply("<not-xml")
    with pytest.raises(smev.SmevError):
        smev.parse_reply("<a/>")


def test_files_transport_and_accept(demo, tmp_path):
    configure(demo, transport="files", adapter_dir=str(tmp_path / "smev"), mnemonic="DELAYU")
    ex = egrn.request_extract(obj(demo), author=user("prop_registry"))
    assert ex.status == Ex.Status.SENT and ex.transport == "files"
    out = tmp_path / "smev" / "out" / f"{ex.message_id}.xml"
    assert out.read_text(encoding="utf-8") == ex.request_xml

    from delayu.services import property_emulators

    inbox = tmp_path / "smev" / "in"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "a.xml").write_text(property_emulators.respond(ex), encoding="utf-8")
    (inbox / "b.xml").write_text("мусор", encoding="utf-8")
    (inbox / "c.xml").write_text(smev.response_envelope("чужой-id", code="0"), encoding="utf-8")
    stats = smev.poll(demo)
    assert stats["received"] == 3 and stats["matched"] == 1 and len(stats["errors"]) == 1
    ex.refresh_from_db()
    assert ex.status == Ex.Status.ANSWERED and ex.result["cad_number"] == "23:43:0000002:3003"
    assert not list(inbox.glob("*.xml")) and len(list((inbox / "processed").glob("*.xml"))) == 3
    assert smev.accept(demo, ex.response_xml) is None


def test_rejected_reply_without_content(demo, tmp_path):
    configure(demo, transport="files", adapter_dir=str(tmp_path / "smev"), mnemonic="DELAYU")
    ex = egrn.request_extract(obj(demo))
    got = smev.accept(demo, smev.response_envelope(ex.message_id, code="SMEV-100", description="Неверная подпись"))
    assert got.status == Ex.Status.REJECTED and "Неверная подпись" in got.error


def test_http_transport_error_and_resend(demo, monkeypatch):
    configure(demo, transport="http", adapter_url="http://127.0.0.1:9", mnemonic="DELAYU")

    def down(self, path, body):
        raise smev.SmevError("Адаптер СМЭВ недоступен: отказ в соединении")

    monkeypatch.setattr(smev.HttpTransport, "_post", down)
    ex = egrn.request_extract(obj(demo))
    assert ex.status == Ex.Status.ERROR and "недоступен" in ex.error
    assert smev.poll(demo)["errors"]

    sent = []
    monkeypatch.setattr(smev.HttpTransport, "_post", lambda self, path, body: sent.append(path) or "")
    smev.resend(ex)
    ex.refresh_from_db()
    assert ex.status == Ex.Status.SENT and ex.attempts == 2 and ex.error == "" and sent == ["/send"]
    with pytest.raises(smev.SmevError):
        smev.resend(ex)


# --- ЕГРН ------------------------------------------------------------------------------------------------

def test_egrn_request_requires_cadastral(demo):
    target = obj(demo)
    target.cadastral_number = "без номера"
    with pytest.raises(egrn.EgrnError):
        egrn.request_extract(target)
    result = egrn.request_many([target, obj(demo, "demo-school")])
    assert len(result["sent"]) == 1 and len(result["skipped"]) == 1


def test_egrn_compare_detects_differences(demo):
    target = obj(demo)
    data = {"cad_number": target.cadastral_number, "area": "90.10", "address": f"Российская Федерация, Краснодарский край, {target.address}",
            "purpose": "Нежилое помещение", "cadastral_value": "1000.00", "cadastral_value_date": "2026-01-01",
            "rights": [], "encumbrances": [{"type": "Аренда", "number": "23-1", "start": "2025-01-01", "end": "",
                                            "party": "ООО", "inn": ""}]}
    codes = {row["code"]: row for row in egrn.compare(target, data)}
    assert set(codes) >= {"area", "purpose", "cadastral_value", "encumbrances"}
    assert "address" not in codes
    assert codes["area"]["applicable"] and not codes["encumbrances"]["applicable"]


def test_egrn_apply_creates_basis_value_and_version(demo):
    registry = user("prop_registry")
    target = obj(demo)
    ex = egrn.request_extract(target, author=registry)
    assert ex.status == Ex.Status.ANSWERED
    assert ex.result["cad_number"] == target.cadastral_number
    applicable = [str(i) for i, row in enumerate(ex.diff) if row["applicable"]]
    codes = {row["code"] for row in ex.diff if row["applicable"]}
    assert "cadastral_value" in codes
    with pytest.raises(egrn.EgrnError):
        egrn.apply_extract(ex, [], user=registry)

    applied = egrn.apply_extract(ex, applicable, user=registry, effective=timezone.localdate())
    ex.refresh_from_db()
    assert ex.status == Ex.Status.APPLIED and ex.basis is not None and applied
    assert ex.basis.kind == PropertyBasisDocument.Kind.EGRN and ex.basis.document.doc_type == DocumentFile.DocType.INCOMING
    value = PropertyValue.objects.get(object=target, kind=PropertyValue.Kind.CADASTRAL, basis=ex.basis)
    assert format(value.amount, "f") == ex.result["cadastral_value"]
    target.refresh_from_db()
    if "area" in codes:
        assert format(target.area.quantize(Decimal("0.01")), "f") == ex.result["area"]
    if "rights" in codes:
        assert target.rights.exclude(egrn_number="").exists()
    with pytest.raises(egrn.EgrnError):
        egrn.apply_extract(ex, applicable, user=registry)

    again = {row["code"] for row in egrn.request_extract(target, author=registry).diff}
    assert "area" not in again and "rights" not in again
    if "area" not in codes:
        assert "cadastral_value" not in again


def test_egrn_not_found_is_rejected(demo, tmp_path):
    from delayu.services import property_emulators

    configure(demo, transport="files", adapter_dir=str(tmp_path / "smev"), mnemonic="DELAYU")
    ex = egrn.request_extract(obj(demo))
    reply = smev.response_envelope(ex.message_id, property_emulators._error("NOT_FOUND", "Объект в ЕГРН не найден"))
    ex = smev.accept(demo, reply)
    assert ex.status == Ex.Status.REJECTED and ex.error == "Объект в ЕГРН не найден" and ex.diff == []


# --- ЕГРЮЛ / ЕГРИП --------------------------------------------------------------------------------------

def test_egrul_apply_keeps_history(demo):
    registry = user("prop_registry")
    tenant = PropertySubject.objects.get(subsystem=demo, inn="2310900003")
    ex = egrul.request(tenant, author=registry)
    assert ex.status == Ex.Status.ANSWERED and ex.result["register"] == "ЕГРЮЛ"
    codes = {row["code"]: i for i, row in enumerate(ex.diff)}
    assert "legal_address" in codes
    assert ex.result["address"].startswith("350000, Краснодарский край, г. Краснодар, ул.")
    applied = egrul.apply(ex, [str(i) for i in codes.values()], user=registry)
    ex.refresh_from_db()
    tenant.refresh_from_db()
    assert tenant.legal_address == ex.result["address"] and applied
    version = tenant.versions.get()
    assert "legal_address" in version.changed_fields and version.data["legal_address"] == "г. Краснодар"
    assert DocumentFile.objects.filter(pk=ex.result["document"], doc_type=DocumentFile.DocType.INCOMING).exists()
    with pytest.raises(egrul.EgrulError):
        egrul.apply(ex, ["0"], user=registry)


def test_egrul_refusals(demo):
    S = PropertySubject
    person = S.objects.create(subsystem=demo, kind=S.Kind.PERSON, name="Физлицо", inn="231000000027")
    with pytest.raises(egrul.EgrulError):
        egrul.request(person)
    bad = S.objects.create(subsystem=demo, kind=S.Kind.LEGAL, name="Короткий ИНН", inn="123")
    with pytest.raises(egrul.EgrulError):
        egrul.request(bad)
    unknown = S.objects.create(subsystem=demo, kind=S.Kind.LEGAL, name="Нет в ЕГРЮЛ", inn="0001234567")
    ex = egrul.request(unknown)
    assert ex.status == Ex.Status.REJECTED and "не найдены" in ex.error
    assert egrul.inn_checksum_ok("7707083893") and not egrul.inn_checksum_ok("7707083890")


# --- ГИС ГМП ---------------------------------------------------------------------------------------------

def _lease_accruals(demo):
    contract = LeaseContract.objects.get(subsystem=demo, legacy_id="demo-lease")
    return list(PropertyAccrual.objects.filter(contract=contract, kind__in=gmp.CHARGE_KINDS, amount__gt=0)
                .order_by("due_date", "pk"))


def _ready_tenant(demo):
    tenant_id = LeaseContract.objects.get(subsystem=demo, legacy_id="demo-lease").tenant_id
    PropertySubject.objects.filter(pk=tenant_id).update(kpp="231001001")


def test_gisgmp_send_accept_and_reject(demo):
    configure(demo, urn="0A1B2C", gisgmp_kbk="92311105074040000120")
    _ready_tenant(demo)
    accruals = _lease_accruals(demo)
    assert accruals
    result = gmp.send_charges(demo, accruals, user=user("prop_finance"))
    assert result["sent"] == len(accruals) and not result["skipped"]
    ex = result["exchanges"][0]
    assert ex.status == Ex.Status.APPLIED and ex.result["accepted"] == len(accruals)
    for a in accruals:
        a.refresh_from_db()
        assert gmp.valid_uin(a.uin) and a.gis_gmp_status == "accepted" and a.gis_gmp_amount == gmp.charge_amount(a)
    assert not gmp.candidates(demo).filter(pk__in=[a.pk for a in accruals]).exists()

    configure(demo, gisgmp_kbk="")
    PropertyAccrual.objects.filter(pk=accruals[0].pk).update(gis_gmp_status="")
    FinancialObligation.objects.filter(pk=accruals[0].obligation_id).update(kbk="123")
    result = gmp.send_charges(demo, [PropertyAccrual.objects.get(pk=accruals[0].pk)])
    accruals[0].refresh_from_db()
    assert accruals[0].gis_gmp_status == "rejected"
    assert result["exchanges"][0].result["rejected"][0]["code"] == "23"


def test_gisgmp_skips_without_requisites(demo):
    configure(demo, urn="0A1B2C", gisgmp_kbk="92311105074040000120")
    accruals = _lease_accruals(demo)
    PropertySubject.objects.filter(pk=accruals[0].contract.tenant_id).update(kpp="")
    result = gmp.send_charges(demo, accruals)
    assert result["sent"] == 0 and len(result["skipped"]) == 1
    assert f"(начислений: {len(accruals)})" in result["skipped"][0] or len(accruals) == 1
    configure(demo, urn="")
    with pytest.raises(gmp.GisGmpError):
        gmp.send_charges(demo, accruals)


def test_gisgmp_clarify_cancel(demo):
    configure(demo, urn="0A1B2C", gisgmp_kbk="92311105074040000120")
    _ready_tenant(demo)
    accruals = _lease_accruals(demo)
    gmp.send_charges(demo, accruals)
    PropertyAccrual.objects.filter(pk=accruals[0].pk).update(gis_gmp_amount=F("gis_gmp_amount") + Decimal("100.00"))
    first = PropertyAccrual.objects.get(pk=accruals[0].pk)
    assert first in gmp.needs_clarify(demo)
    result = gmp.send_charges(demo, gmp.needs_clarify(demo), change="clarify")
    first.refresh_from_db()
    assert result["sent"] == 1 and first.gis_gmp_amount == gmp.charge_amount(first)
    assert 'meaning="2"' in result["exchanges"][0].request_xml
    assert first not in gmp.needs_clarify(demo)

    result = gmp.send_charges(demo, [first], change="cancel", reason="Выставлено ошибочно")
    first.refresh_from_db()
    assert first.gis_gmp_status == "cancelled" and 'meaning="3"' in result["exchanges"][0].request_xml
    skipped = gmp.send_charges(demo, [first], change="clarify")
    assert skipped["sent"] == 0 and "не принято" in skipped["skipped"][0]


def test_gisgmp_payments_settle_and_dedupe(demo):
    configure(demo, urn="0A1B2C", gisgmp_kbk="92311105074040000120")
    _ready_tenant(demo)
    accruals = _lease_accruals(demo)
    gmp.send_charges(demo, accruals)
    start = min(a.due_date for a in accruals) - timedelta(days=10)
    end = timezone.localdate()
    ex = gmp.request_payments(demo, start, end, user=user("prop_finance"))
    assert ex.status == Ex.Status.APPLIED
    r = ex.result
    if r["received"] == 0:
        assert not PaymentImport.objects.filter(file_format=PaymentImport.Format.GISGMP).exists()
        return
    assert r["created"] == r["received"] and r["settled"] >= 1
    batch = PaymentImport.objects.get(pk=r["import"])
    assert batch.file_format == PaymentImport.Format.GISGMP and batch.created == r["created"]
    paid = PropertyAccrual.objects.filter(pk__in=[a.pk for a in accruals], gis_gmp_status__in=("paid", "partial"))
    assert paid.count() == r["settled"]
    assert Payment.objects.filter(subsystem=demo, uin__in=paid.values("uin")).count() == r["created"]

    again = gmp.request_payments(demo, start, end)
    assert again.result["created"] == 0 and again.result["known"] == r["received"]
    with pytest.raises(gmp.GisGmpError):
        gmp.request_payments(demo, end, start)


# --- ГАР ---------------------------------------------------------------------------------------------------

def test_gar_import_update_deactivate(demo):
    region = "99"
    stale = GarObject.objects.create(region=region, kind=GarObject.Kind.HOUSE, objectid=1, guid="old", name="1", level=10,
                                     full_address="Старый адрес", search="старый адрес")
    log = gar.import_archive(gar.demo_archive(region), file_name="demo.zip", region=region)
    assert log.created == GarObject.objects.filter(region=region).count() - 1 and log.deactivated == 1
    stale.refresh_from_db()
    assert not stale.is_active
    again = gar.import_archive(gar.demo_archive(region), file_name="demo.zip", region=region, full=False)
    assert again.created == 0 and again.updated == log.created and again.deactivated == 0
    house = GarObject.objects.get(region=region, kind=GarObject.Kind.HOUSE, full_address__contains="Красная", name="122")
    assert house.full_address == "Краснодарский край, г. Краснодар, ул. Красная, д. 122"
    assert gar.match("г. Краснодар, ул. Красная, д. 122", region=region)[0] == house
    street, reason = gar.match("г. Краснодар, ул. Красная, д. 999", region=region)
    assert street is not None and street.kind == GarObject.Kind.ADDR and not reason
    assert gar.match("г. Сочи, ул. Морская, 1", region=region) == (None, "адрес не найден в ГАР")
    assert [g.pk for g in gar.search("красная 122", region=region)] == [house.pk]
    assert GarImport.objects.filter(region=region).count() == 2
    with pytest.raises(gar.GarError):
        gar.import_archive(_zip({"readme.txt": b"x"}), file_name="bad.zip", region=region)


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_gar_land_prefers_stead(demo):
    region = smev.settings_for(demo).gar_region
    stead, _ = gar.match("г. Краснодар, ул. Демонстрационная, 1", region=region, land=True)
    house, _ = gar.match("г. Краснодар, ул. Демонстрационная, 1", region=region, land=False)
    assert stead is not None and stead.kind == GarObject.Kind.STEAD
    assert house is not None and house.kind == GarObject.Kind.HOUSE


def test_gar_auto_bind_and_replace_address(demo):
    region = smev.settings_for(demo).gar_region
    assert GarObject.objects.filter(region=region).exists()
    rows = gar.suggestions(demo, region=region)
    assert rows and all(r["object"].kind in gar.ADDRESSED_KINDS for r in rows)
    assert not gar.unbound(demo).filter(kind=PropertyObject.Kind.VEHICLE).exists()
    matched = [r for r in rows if r["gar"] is not None]
    result = gar.auto_bind(demo, region=region)
    assert result["bound"] == len(matched)
    if matched:
        target = PropertyObject.objects.get(pk=matched[0]["object"].pk)
        assert target.gar_guid == matched[0]["gar"].guid
        gar.bind(target, matched[0]["gar"], replace_address=True)
        target.refresh_from_db()
        assert target.address == matched[0]["gar"].full_address


# --- почта --------------------------------------------------------------------------------------------------

@pytest.fixture
def mailbox(demo):
    MailTransportConfig.objects.update_or_create(subsystem=demo, defaults={"is_enabled": True})
    with override_settings(EMAIL_HOST="smtp.test", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
        yield mail.outbox


def test_claim_email(demo, mailbox):
    claim = Claim.objects.filter(subsystem=demo, status=Claim.Status.DRAFT).select_related("tenant").first()
    assert claim is not None
    PropertySubject.objects.filter(pk=claim.tenant_id).update(email="")
    claim.tenant.refresh_from_db()
    with pytest.raises(pmail.MailError):
        pmail.send_claim(claim)
    PropertySubject.objects.filter(pk=claim.tenant_id).update(email="tenant@demo.example")
    claim.tenant.refresh_from_db()
    to = pmail.send_claim(claim)
    claim.refresh_from_db()
    assert to == "tenant@demo.example" and claim.status == Claim.Status.SENT
    assert claim.delivery == Claim.Delivery.EMAIL
    message = mailbox[-1]
    assert message.to == ["tenant@demo.example"] and message.attachments[0][0].endswith(".docx")


def test_claim_email_without_transport(demo):
    claim = Claim.objects.filter(subsystem=demo, status=Claim.Status.DRAFT).select_related("tenant").first()
    PropertySubject.objects.filter(pk=claim.tenant_id).update(email="tenant@demo.example")
    claim.tenant.refresh_from_db()
    MailTransportConfig.objects.update_or_create(subsystem=demo, defaults={"is_enabled": False})
    with pytest.raises(pmail.MailError, match="не настроен"):
        pmail.send_claim(claim)
    claim.refresh_from_db()
    assert claim.status == Claim.Status.DRAFT


def test_rent_notices_mail(demo, mailbox, monkeypatch):
    contract = LeaseContract.objects.select_related("tenant").get(subsystem=demo, legacy_id="demo-lease")
    day = timezone.localdate()
    change = {"contract": contract, "effective_from": day}
    from delayu.services import property_reports

    monkeypatch.setattr(property_reports, "rent_changes", lambda *a, **k: [change, change])
    monkeypatch.setattr(property_reports, "rent_notice_docx", lambda *a, **k: b"docx")
    PropertySubject.objects.filter(pk=contract.tenant_id).update(email="")
    contract.tenant.refresh_from_db()
    result = pmail.send_rent_notices(demo, day, day)
    assert not result["sent"] and len(result["failed"]) == 2
    contract.tenant.email = "arenda@demo.example"
    result = pmail.send_rent_notices(demo, day, day)
    assert len(result["sent"]) == 2 and len(mailbox) == 2


# --- страницы и права ----------------------------------------------------------------------------------

def test_pages_render(demo, client):
    login(client, "prop_registry")
    exchange = Ex.objects.filter(subsystem=demo).first()
    for name, kwargs in (("property-integrations", {}), ("property-gisgmp", {}), ("property-gar", {}),
                         ("property-integration", {"pk": exchange.pk})):
        response = client.get(reverse(name, kwargs=kwargs))
        assert response.status_code == 200, name
    assert client.get(reverse("property-integrations") + "?service=egrn&status=answered&q=23:43").status_code == 200
    assert client.get(reverse("property-gar") + "?q=Красная").status_code == 200
    response = client.get(reverse("property-integration", kwargs={"pk": exchange.pk}) + "?download=request")
    assert response.status_code == 200 and b"ClientMessage" in response.content
    assert client.get(reverse("property-integration-settings")).status_code == 403
    assert client.get(reverse("property-object-detail", kwargs={"pk": obj(demo).pk})).status_code == 200


def test_access_without_p10(demo, client):
    login(client, "prop_uzhv")
    assert client.get(reverse("property-integrations")).status_code == 403
    assert client.post(reverse("property-egrn-request"), {"ids": [obj(demo).pk]}).status_code == 403
    login(client, "prop_viewer")
    tenant = PropertySubject.objects.get(subsystem=demo, inn="2310900003")
    assert client.post(reverse("property-egrul-request", kwargs={"pk": tenant.pk})).status_code == 403


def test_egrn_views_flow(demo, client):
    login(client, "prop_registry")
    target = obj(demo)
    response = client.post(reverse("property-egrn-request"), {"ids": [target.pk]})
    exchange = Ex.objects.filter(subsystem=demo, object=target).order_by("-pk").first()
    assert response.status_code == 302 and response.url == reverse("property-integration", kwargs={"pk": exchange.pk})
    rows = [str(i) for i, row in enumerate(exchange.diff) if row["applicable"]]
    response = client.post(response.url, {"rows": rows, "effective": timezone.localdate().isoformat()})
    exchange.refresh_from_db()
    assert response.status_code == 302 and exchange.status == Ex.Status.APPLIED

    login(client, "prop_finance")
    other = egrn.request_extract(target)
    assert client.post(reverse("property-integration", kwargs={"pk": other.pk}), {"action": "close"}).status_code == 403
    login(client, "prop_registry")
    client.post(reverse("property-integration", kwargs={"pk": other.pk}), {"action": "close"})
    other.refresh_from_db()
    assert other.status == Ex.Status.APPLIED and other.result["applied"] == []


def test_egrul_view_flow(demo, client):
    login(client, "prop_registry")
    tenant = PropertySubject.objects.get(subsystem=demo, inn="2310900003")
    response = client.post(reverse("property-egrul-request", kwargs={"pk": tenant.pk}))
    exchange = Ex.objects.filter(subsystem=demo, subject=tenant).order_by("-pk").first()
    assert response.url == reverse("property-integration", kwargs={"pk": exchange.pk})
    assert client.get(reverse("property-subject-detail", kwargs={"pk": tenant.pk})).status_code == 200


def test_gisgmp_views(demo, client):
    configure(demo, urn="0A1B2C", gisgmp_kbk="92311105074040000120")
    _ready_tenant(demo)
    login(client, "prop_registry")
    assert client.post(reverse("property-gisgmp"), {"action": "send"}).status_code == 403
    login(client, "prop_finance")
    response = client.post(reverse("property-gisgmp"), {"action": "send"}, follow=True)
    assert response.status_code == 200
    assert PropertyAccrual.objects.filter(contract__subsystem=demo, gis_gmp_status="accepted").exists()
    response = client.post(reverse("property-gisgmp"), {"action": "payments", "start": "2020-01-01",
                                                        "end": timezone.localdate().isoformat()}, follow=True)
    assert "Платежей получено" in response.content.decode()
    accrual = PropertyAccrual.objects.filter(contract__subsystem=demo, gis_gmp_status="accepted").first()
    if accrual is not None:
        response = client.post(reverse("property-gisgmp"), {"action": "cancel", "pk": accrual.pk, "reason": ""}, follow=True)
        assert "Укажите причину" in response.content.decode()


def test_settings_view(demo, client, no_2fa):
    login(client, "prop_admin")
    url = reverse("property-integration-settings")
    assert client.get(url).status_code == 200
    base = {"transport": "emulator", "mnemonic": "", "urn": "zzz", "gisgmp_kbk": "1", "gar_region": "23"}
    response = client.post(url, base)
    assert response.status_code == 200
    form = response.context["form"]
    assert "urn" in form.errors and "gisgmp_kbk" in form.errors
    response = client.post(url, {**base, "transport": "http", "urn": "0a1b2c", "gisgmp_kbk": "92311105074040000120"})
    assert "adapter_url" in response.context["form"].errors and "mnemonic" in response.context["form"].errors
    response = client.post(url, {**base, "urn": "0a1b2c", "gisgmp_kbk": "92311105074040000120", "test_mode": "on"})
    assert response.status_code == 302
    assert smev.settings_for(demo).urn == "0A1B2C"


def test_gar_view_rights(demo, client, no_2fa):
    login(client, "prop_finance")
    assert client.post(reverse("property-gar"), {"action": "demo"}).status_code == 403
    assert client.post(reverse("property-gar"), {"action": "auto"}).status_code == 403
    login(client, "prop_admin")
    response = client.post(reverse("property-gar"), {"action": "demo"}, follow=True)
    assert "ГАР загружен" in response.content.decode()
    response = client.post(reverse("property-gar"), {"action": "auto"}, follow=True)
    assert "Привязано однозначно" in response.content.decode()


def test_hub_poll_and_resend(demo, client, monkeypatch):
    configure(demo, transport="http", adapter_url="http://127.0.0.1:9", mnemonic="DELAYU")
    monkeypatch.setattr(smev.HttpTransport, "_post", lambda self, path, body: (_ for _ in ()).throw(
        smev.SmevError("Адаптер СМЭВ недоступен")))
    failed = egrn.request_extract(obj(demo))
    login(client, "prop_registry")
    response = client.post(reverse("property-integrations"), {"action": "resend", "pk": failed.pk}, follow=True)
    assert "Отправить не удалось" in response.content.decode()
    monkeypatch.setattr(smev.HttpTransport, "_post", lambda self, path, body: "")
    client.post(reverse("property-integrations"), {"action": "resend", "pk": failed.pk})
    failed.refresh_from_db()
    assert failed.status == Ex.Status.SENT


def test_claim_email_view(demo, client, mailbox):
    claim = Claim.objects.filter(subsystem=demo, status=Claim.Status.DRAFT).first()
    PropertySubject.objects.filter(pk=claim.tenant_id).update(email="tenant@demo.example")
    login(client, "prop_finance")
    assert client.post(reverse("property-claim-email", kwargs={"pk": claim.pk})).status_code == 403
    login(client, "prop_legal")
    response = client.post(reverse("property-claim-email", kwargs={"pk": claim.pk}), follow=True)
    assert "направлена на tenant@demo.example" in response.content.decode()
    assert len(mailbox) == 1


# --- команды и демо-данные -----------------------------------------------------------------------------

def test_commands(demo):
    configure(demo, urn="0A1B2C", gisgmp_auto_payments=True)
    out = io.StringIO()
    call_command("property_integrations_run", stdout=out)
    assert "property-krd" in out.getvalue() and "запрос платежей ГИС ГМП" in out.getvalue()
    out = io.StringIO()
    call_command("property_integrations_run", stdout=out)
    assert "запрос платежей" not in out.getvalue()
    out = io.StringIO()
    call_command("property_gar_import", "demo", "--region", "98", stdout=out)
    assert "ГАР 98: добавлено" in out.getvalue()


def test_seed_demo_integrations(demo):
    cfg = smev.settings_for(demo)
    assert cfg.urn == "0A1B2C" and len(cfg.gisgmp_kbk) == 20
    assert GarObject.objects.filter(region=cfg.gar_region, is_active=True).exists()
    assert Ex.objects.filter(subsystem=demo, service=Ex.Service.EGRN, status=Ex.Status.ANSWERED).exists()
    call_command("seed_property", verbosity=0)
    assert Ex.objects.filter(subsystem=demo).count() == 1


def test_envelope_is_well_formed(demo):
    cfg = configure(demo, test_mode=False)
    xml = smev.envelope(cfg, "id-2", etree.Element("x"))
    root = etree.fromstring(xml.encode("utf-8"))
    assert root.tag.endswith("ClientMessage") and "testMessage" not in xml

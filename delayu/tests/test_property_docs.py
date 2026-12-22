import base64
import io
import sys
from datetime import UTC, datetime, timedelta

import pytest
from asn1crypto import cms
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from docx import Document

from delayu.models import (
    Correspondence,
    DocumentSignature,
    IntegrationMessage,
    Notification,
    PropertyDocument,
    PropertyObject,
    Subsystem,
    TaskItem,
)
from delayu.models_property_claims import Claim
from delayu.models_property_contracts import LeaseContract
from delayu.services import property_claims as pc
from delayu.services import property_docs as pd
from delayu.services import property_sed as sed
from delayu.services import property_signatures as ps
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    return tmp_path


@pytest.fixture
def demo(db, media):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def lawyer(demo):
    return User.objects.get(username="prop_legal")


def login(client, username):
    user = User.objects.get(username=username)
    client.force_login(user)
    return user


def lease(demo):
    return LeaseContract.objects.get(subsystem=demo, legacy_id="demo-lease")


def _name(cn: str, inn: str = "") -> x509.Name:
    attrs = [x509.NameAttribute(NameOID.COMMON_NAME, cn), x509.NameAttribute(NameOID.SURNAME, "Петров"),
             x509.NameAttribute(NameOID.GIVEN_NAME, "Пётр Петрович"), x509.NameAttribute(NameOID.TITLE, "Начальник отдела")]
    if inn:
        attrs.append(x509.NameAttribute(x509.ObjectIdentifier(ps.OID_INN), inn))
    return x509.Name(attrs)


def make_cert(key=None, *, days=365, start=-1, issuer=None, issuer_key=None, cn="Петров Пётр", ca=False):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(UTC)
    subject = _name(cn, "231000000001")
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer.subject if issuer else subject)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now + timedelta(days=start)).not_valid_after(now + timedelta(days=start + days)))
    if ca:
        builder = builder.add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    cert = builder.sign(issuer_key or key, hashes.SHA256())
    return key, cert


def sign(data: bytes, key, cert, extra=None) -> bytes:
    b = pkcs7.PKCS7SignatureBuilder().set_data(data).add_signer(cert, key, hashes.SHA256())
    for c in extra or []:
        b = b.add_certificate(c)
    return b.sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary])


def docx_bytes(text="Текст письма") -> bytes:
    d = Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# --- электронная подпись ----------------------------------------------------------------------

def test_signature_verification(settings, tmp_path):
    data = b"document body"
    for key in (None, ec.generate_private_key(ec.SECP256R1())):
        key, cert = make_cert(key)
        der = sign(data, key, cert)
        r = ps.verify_cades(data, der)
        assert r["status"] == DocumentSignature.Status.VALID, r["message"]
        assert r["signer_name"] == "Петров Пётр Петрович" and r["signer_inn"] == "231000000001"
        assert r["signer_title"] == "Начальник отдела" and r["signing_time"] is not None
        assert ps.verify_cades(b"changed", der)["status"] == DocumentSignature.Status.INVALID
        assert ps.verify_cades(data, base64.b64encode(der))["status"] == DocumentSignature.Status.VALID
        pem = b"-----BEGIN PKCS7-----\n" + base64.encodebytes(der) + b"-----END PKCS7-----\n"
        assert ps.verify_cades(data, pem)["status"] == DocumentSignature.Status.VALID
    with pytest.raises(ps.SignatureError):
        ps.verify_cades(data, b"not a signature")
    old_key, old_cert = make_cert(start=-400, days=30)
    expired = ps.verify_cades(data, sign(data, old_key, old_cert))
    assert expired["status"] == DocumentSignature.Status.INVALID and "не действовал" in expired["message"]

    ca_key, ca_cert = make_cert(ca=True, cn="Тестовый УЦ")
    leaf_key, leaf_cert = make_cert(issuer=ca_cert, issuer_key=ca_key)
    roots = tmp_path / "roots"
    roots.mkdir()
    settings.DELAYU_KEP_TRUSTED_ROOTS = str(roots)
    der = sign(data, leaf_key, leaf_cert)
    (roots / "ca.cer").write_bytes(ca_cert.public_bytes(serialization.Encoding.DER))
    ok = ps.verify_cades(data, der)
    assert ok["status"] == DocumentSignature.Status.VALID and "доверенного УЦ" in ok["message"]
    (roots / "ca.cer").unlink()
    _, other_ca = make_cert(ca=True, cn="Чужой УЦ")
    (roots / "other.pem").write_bytes(other_ca.public_bytes(serialization.Encoding.PEM))
    bad = ps.verify_cades(data, der)
    assert bad["status"] == DocumentSignature.Status.INVALID and "издателя" in bad["message"]


def _as_gost(der: bytes) -> bytes:
    info = cms.ContentInfo.load(der)
    signer = info["content"]["signer_infos"][0]
    signer["digest_algorithm"] = {"algorithm": "1.2.643.7.1.1.2.2"}
    return info.dump(force=True)


def test_gost_signature_needs_csp(settings):
    data = b"gost document"
    key, cert = make_cert()
    der = _as_gost(sign(data, key, cert))
    settings.DELAYU_KEP_VERIFY_CMD = None
    r = ps.verify_cades(data, der)
    assert r["status"] == DocumentSignature.Status.UNVERIFIED and "КриптоПро" in r["message"]
    assert "34.11-2012" in r["algorithm"] and r["signer_inn"] == "231000000001"
    settings.DELAYU_KEP_VERIFY_CMD = [sys.executable, "-c", "import sys, pathlib; sys.exit(0 if pathlib.Path(sys.argv[1]).exists() else 3)", "{sig}"]
    r = ps.verify_cades(data, der)
    assert r["status"] == DocumentSignature.Status.VALID and r["backend"] == "cryptopro"
    settings.DELAYU_KEP_VERIFY_CMD = [sys.executable, "-c", "import sys; print('Signature mismatch'); sys.exit(1)"]
    r = ps.verify_cades(data, der)
    assert r["status"] == DocumentSignature.Status.INVALID and "Signature mismatch" in r["message"]


def test_attach_signature_versions_and_stamp(demo, lawyer):
    doc = pd.create_document(demo, lawyer, direction="out", category="notice", title="Уведомление об индексации",
                             file_name="notice.docx", content=docx_bytes(), contract=lease(demo))
    assert doc.subject_id == lease(demo).tenant_id and doc.property_object_id is not None
    with doc.file.file.open("rb") as fh:
        content = fh.read()
    key, cert = make_cert()
    sig = ps.attach_signature(doc, sign(content, key, cert), lawyer, filename="notice.docx.sig")
    assert sig.status == DocumentSignature.Status.VALID and sig.content_sha256
    doc.file.refresh_from_db()
    assert doc.file.is_signed and doc.file.signature_meta["serial"] == sig.cert_serial
    stamped, name = ps.stamped_copy(doc)
    text = "\n".join(c.text for t in Document(io.BytesIO(stamped)).tables for r in t.rows for c in r.cells)
    assert "ДОКУМЕНТ ПОДПИСАН" in text and sig.cert_serial in text and name.endswith("_ЭП.docx")
    bad = ps.attach_signature(doc, sign(b"other", key, cert), lawyer)
    assert bad.status == DocumentSignature.Status.INVALID
    pd.replace_file(doc, lawyer, "notice_v2.docx", docx_bytes("Исправленный текст"))
    doc.refresh_from_db()
    assert doc.file.version == 2 and doc.file.is_current
    assert doc.file.version_siblings().count() == 2
    with pytest.raises(ps.SignatureError):
        ps.stamped_copy(doc)
    assert ps.recheck(sig).status == DocumentSignature.Status.VALID


# --- согласование, регистрация, СЭД -----------------------------------------------------------

def test_approval_register_and_sed_registration(demo, lawyer):
    boss = User.objects.get(username="prop_admin")
    doc = pd.create_document(demo, lawyer, direction="out", category="letter", title="Письмо арендатору",
                             file_name="letter.docx", content=docx_bytes(), contract=lease(demo))
    with pytest.raises(sed.SedError):
        sed.queue_document(doc, lawyer)
    pd.start_approval(doc, lawyer, approvers=[lawyer, boss])
    assert doc.status == PropertyDocument.Status.APPROVAL
    with pytest.raises(pd.DocError):
        pd.decide(doc, boss, approved=True)
    with pytest.raises(pd.DocError):
        pd.register(doc, lawyer)
    pd.decide(doc, lawyer, approved=True)
    with pytest.raises(pd.DocError):
        pd.decide(doc, boss, approved=False)
    pd.decide(doc, boss, approved=False, comment="Уточнить сумму")
    doc.refresh_from_db()
    assert doc.status == PropertyDocument.Status.REJECTED
    assert Notification.objects.filter(user=lawyer, title__startswith="Возвращён").exists()
    pd.replace_file(doc, lawyer, "letter2.docx", docx_bytes("v2"))
    pd.start_approval(doc, lawyer, approvers=[boss])
    pd.decide(doc, boss, approved=True)
    doc.refresh_from_db()
    assert doc.status == PropertyDocument.Status.APPROVED
    pd.register(doc, lawyer)
    assert doc.reg_number and doc.correspondence.direction == Correspondence.Direction.OUT
    with pytest.raises(pd.DocError):
        pd.register(doc, lawyer)

    sed.queue_document(doc, lawyer)
    with pytest.raises(sed.SedError):
        sed.queue_document(doc, lawyer)
    stats = sed.exchange(demo, lawyer)
    doc.refresh_from_db()
    assert stats["registered"] == 1 and stats["errors"] == 0
    assert doc.sed_status == PropertyDocument.SedStatus.REGISTERED
    assert doc.sed_number.endswith("-СЭД/" + timezone.localdate().strftime("%y")) and doc.sed_date == timezone.localdate()
    assert doc.status == PropertyDocument.Status.SENT
    assert Correspondence.objects.get(pk=doc.correspondence_id).status == Correspondence.Status.SENT
    out = IntegrationMessage.objects.get(endpoint__code=sed.ENDPOINT_CODE, payload__packet=sed.DOCUMENT, payload__document=doc.pk)
    assert out.status == IntegrationMessage.Status.SENT and out.payload["ack"]["accepted"] is True
    pkt = sed.parse_packet(out.payload["xml"].encode())
    assert pkt["document"]["number"] == doc.reg_number and pkt["document"]["uid"] == str(doc.sed_uid)
    assert pkt["files"][0]["name"].startswith("letter2") and pkt["files"][0]["data"] == doc.file.file.open("rb").read()


def test_packet_roundtrip_and_signatures_in_packet(demo, lawyer):
    doc = pd.create_document(demo, lawyer, direction="out", category="extract", title="Выписка", file_name="v.docx",
                             content=docx_bytes())
    with doc.file.file.open("rb") as fh:
        content = fh.read()
    key, cert = make_cert()
    ps.attach_signature(doc, sign(content, key, cert), lawyer)
    doc.attachments.add(pd.store_file(demo, lawyer, title="Приложение", name="plan.pdf", content=b"%PDF-1.4", doc_type="attachment"))
    pd.register(doc, lawyer)
    msg = sed.queue_document(doc, lawyer)
    pkt = sed.parse_packet(msg.payload["xml"].encode("utf-8"))
    assert pkt["type"] == sed.DOCUMENT and pkt["version"] == sed.VERSION and pkt["source"]
    assert pkt["document"]["kind"] == "Выписка из реестра" and len(pkt["files"]) == 2
    assert pkt["files"][0]["eds"] and ps.verify_cades(content, pkt["files"][0]["eds"][0]["data"])["status"] == "valid"
    assert pkt["files"][1]["group"] == "Приложение" and pkt["files"][1]["data"] == b"%PDF-1.4"
    assert b'xmlns:xdms="http://www.infpres.com/IEDMS"' in msg.payload["xml"].encode()
    _, raw = sed.build_ack(org_uid="1", org_name="X", acked_uid="abc", accepted=False, comment="нет")
    assert sed.parse_packet(raw)["ack"] == {"uid": "abc", "accepted": False, "comment": "нет", "time": sed.parse_packet(raw)["ack"]["time"]}
    with pytest.raises(sed.SedError):
        sed.parse_packet(b"<a/>")
    with pytest.raises(sed.SedError):
        sed.parse_packet(b"<!DOCTYPE x [<!ENTITY e SYSTEM 'file:///etc/passwd'>]><x>&e;</x>")


def test_transport_errors_retry_and_refusal(demo, lawyer, media):
    doc = pd.create_document(demo, lawyer, direction="out", category="letter", title="Письмо", file_name="l.txt", content=b"x")
    pd.register(doc, lawyer)
    ep = sed.get_endpoint(demo)
    good = ep.config["folder"]
    blocker = media / "blocked"
    blocker.write_text("not a folder")
    ep.config["folder"] = str(blocker)
    ep.max_retries = 2
    ep.save()
    msg = sed.queue_document(doc, lawyer)
    sed.send_pending(ep)
    msg.refresh_from_db()
    doc.refresh_from_db()
    assert msg.status == IntegrationMessage.Status.FAILED and "недоступен" in msg.error_text
    assert doc.sed_status == PropertyDocument.SedStatus.ERROR
    with pytest.raises(sed.SedError):
        sed.exchange(demo, lawyer)
    msg.refresh_from_db()
    assert msg.status == IntegrationMessage.Status.DEAD_LETTER and msg.retry_count == 2
    ep.config["folder"] = good
    ep.save()
    sed.retry(msg)
    msg.refresh_from_db()
    assert msg.status == IntegrationMessage.Status.SENT
    sed.exchange(demo, lawyer)
    doc.refresh_from_db()
    assert doc.sed_status == PropertyDocument.SedStatus.REGISTERED

    emu = sed.emulator(ep)
    emu._reply(sed.build_notification(org_uid=emu.org_uid, org_name="СЭД", kind=sed.REFUSED, foundation_uid=str(doc.sed_uid),
                                      text="Неверный адресат"))
    stats = sed.receive(ep, lawyer)
    doc.refresh_from_db()
    assert stats["refused"] == 1 and doc.sed_status == PropertyDocument.SedStatus.REFUSED and "Неверный адресат" in doc.sed_note


def test_platform_queue_delegates_to_sed(demo, lawyer):
    from delayu.services.integrations import process_pending_queue

    doc = pd.create_document(demo, lawyer, direction="out", category="letter", title="Письмо", file_name="l.txt", content=b"x")
    pd.register(doc, lawyer)
    msg = sed.queue_document(doc, lawyer)
    process_pending_queue(demo)
    msg.refresh_from_db()
    assert msg.status == IntegrationMessage.Status.SENT
    assert list(sed.transport(msg.endpoint).out_dir.glob(f"*_{msg.external_id}.xml"))


def test_incoming_from_sed_creates_task_and_reports_execution(demo, lawyer):
    ep = sed.get_endpoint(demo)
    ep.config["default_assignee"] = lawyer.pk
    ep.save()
    contract = lease(demo)
    uid = sed.demo_incoming(demo, contract=contract, days=7)
    stats = sed.exchange(demo)
    assert stats["incoming"] == 1 and stats["errors"] == 0
    doc = PropertyDocument.objects.get(sed_uid=uid)
    assert doc.direction == PropertyDocument.Direction.IN and doc.category == PropertyDocument.Category.APPLICATION
    assert doc.contract_id == contract.pk and doc.subject_id == contract.tenant_id
    assert doc.status == PropertyDocument.Status.IN_WORK and doc.reg_number and doc.ext_number.startswith("ВХ-")
    assert doc.due_date == timezone.localdate() + timedelta(days=7)
    task = TaskItem.objects.get(pk=doc.task_id)
    assert task.assignee_id == lawyer.pk and task.due_date == doc.due_date and doc.reg_number in task.title
    assert Notification.objects.filter(user=lawyer, title__startswith="Поручение").exists()
    notes = set(IntegrationMessage.objects.filter(endpoint=ep, direction="out", payload__document=doc.pk)
                .values_list("payload__note", flat=True))
    assert {sed.REGISTERED, sed.EXECUTOR} <= notes

    folder = sed.transport(ep).in_dir / "processed"
    packet = next(p for p in folder.glob("*.xml") if uid in p.read_text(encoding="utf-8"))
    (sed.transport(ep).in_dir / ("again_" + packet.name)).write_bytes(packet.read_bytes())
    assert sed.exchange(demo)["incoming"] == 0
    assert PropertyDocument.objects.filter(sed_uid=uid).count() == 1

    with pytest.raises(pd.DocError):
        pd.execute(doc, lawyer, note="")
    pd.execute(doc, lawyer, note="Ответ направлен заявителю")
    task.refresh_from_db()
    assert task.kanban_column == TaskItem.KanbanColumn.DONE and task.completed_at
    assert Correspondence.objects.get(pk=doc.correspondence_id).status == Correspondence.Status.CLOSED
    sed.exchange(demo)
    report = IntegrationMessage.objects.get(endpoint=ep, direction="out", payload__note=sed.REPORT, payload__document=doc.pk)
    assert report.status == IntegrationMessage.Status.SENT
    assert sed.parse_packet(report.payload["xml"].encode())["notification"]["report"] == "Ответ направлен заявителю"


def test_incoming_without_assignee_and_bad_packets(demo, lawyer):
    ep = sed.get_endpoint(demo)
    uid = sed.demo_incoming(demo)
    sed.exchange(demo, lawyer)
    doc = PropertyDocument.objects.get(sed_uid=uid)
    assert doc.status == PropertyDocument.Status.REGISTERED and doc.task_id is None
    assert doc.category == PropertyDocument.Category.REQUEST
    pd.assign(doc, lawyer, assignee=lawyer, comment="Подготовить ответ")
    assert doc.status == PropertyDocument.Status.IN_WORK and doc.task_id

    t = sed.transport(ep)
    (t.in_dir / "broken.xml").write_bytes(b"<not-xml")
    _, orphan = sed.build_notification(org_uid="x", org_name="СЭД", kind=sed.REGISTERED, foundation_uid="unknown-uid",
                                       number="1", day=timezone.localdate())
    (t.in_dir / "orphan.xml").write_bytes(orphan)
    stats = sed.receive(ep, lawyer)
    assert stats["errors"] == 2
    assert (t.in_dir / "error" / "broken.xml").exists() and (t.in_dir / "error" / "orphan.xml").exists()
    failed = IntegrationMessage.objects.filter(endpoint=ep, direction="in", status=IntegrationMessage.Status.FAILED)
    assert failed.count() == 2
    neg = IntegrationMessage.objects.filter(endpoint=ep, direction="out", payload__packet=sed.ACK, status="pending")
    assert any("<xdms:accepted>false</xdms:accepted>" in m.payload["xml"] for m in neg)


def test_claims_and_extracts_in_registry(demo, lawyer):
    claim = Claim.objects.get(subsystem=demo, contract=lease(demo))
    doc = PropertyDocument.objects.get(claim=claim)
    assert doc.category == PropertyDocument.Category.CLAIM and doc.file_id == claim.document_id
    assert doc.correspondence_id == claim.correspondence_id and doc.contract_id == claim.contract_id
    draft = Claim.objects.get(subsystem=demo, status=Claim.Status.DRAFT)
    pc.cancel_claim(draft, reason="Оплачено до направления")
    assert PropertyDocument.objects.get(claim=draft).status == PropertyDocument.Status.CANCELLED

    from delayu.services.property_extract import issue_extract

    obj = PropertyObject.objects.filter(subsystem=demo, status=PropertyObject.Status.ACTIVE).first()
    ex = issue_extract(demo, [obj], day=timezone.localdate(), user=lawyer, recipient="Синтетический заявитель")
    edoc = PropertyDocument.objects.get(category=PropertyDocument.Category.EXTRACT, file=ex.document)
    assert edoc.property_object_id == obj.pk and edoc.counterparty == "Синтетический заявитель"


# --- экраны и права -------------------------------------------------------------------------

def test_pages_and_actions(client, demo):
    user = login(client, "prop_legal")
    contract = lease(demo)
    url = reverse("property-documents")
    assert client.get(url).status_code == 200
    assert client.get(url + "?mine=approval").status_code == 200
    assert client.get(url + "?export=xlsx")["Content-Type"].startswith("application/vnd.openxmlformats")
    assert client.get(reverse("property-document-create") + f"?contract={contract.pk}").status_code == 200
    r = client.post(reverse("property-document-create"), {
        "direction": "out", "category": "letter", "title": "Письмо о сверке расчётов", "contract_number": contract.number,
        "file": SimpleUploadedFile("sverka.docx", docx_bytes()),
    })
    doc = PropertyDocument.objects.get(title="Письмо о сверке расчётов")
    assert r.status_code == 302 and doc.contract_id == contract.pk and doc.file_id
    bad = client.post(reverse("property-document-create"), {"direction": "in", "category": "letter", "title": "Без файла",
                                                            "contract_number": "НЕТ-ТАКОГО"})
    assert bad.status_code == 200 and "не найден" in bad.content.decode()

    detail = reverse("property-document-detail", args=[doc.pk])
    assert client.get(detail).status_code == 200
    client.post(detail, {"action": "approval", "approvers": [user.pk]})
    client.post(detail, {"action": "decide", "decision": "approve"})
    client.post(detail, {"action": "register"})
    doc.refresh_from_db()
    assert doc.status == PropertyDocument.Status.REGISTERED
    with doc.file.file.open("rb") as fh:
        content = fh.read()
    key, cert = make_cert()
    client.post(detail, {"action": "sign", "signature": SimpleUploadedFile("s.sig", sign(content, key, cert))})
    client.post(detail, {"action": "sign_browser", "signature": base64.b64encode(sign(content, key, cert)).decode()})
    assert doc.signatures.filter(status="valid").count() == 2
    assert client.get(detail + "?download=stamp")["Content-Type"].startswith("application/vnd.openxmlformats")
    assert client.get(detail + "?download=file").status_code == 200
    client.post(detail, {"action": "sed"})
    doc.refresh_from_db()
    assert doc.sed_status == PropertyDocument.SedStatus.REGISTERED
    page = client.get(detail).content.decode()
    assert doc.sed_number in page and "Подписан ЭП" in page
    msg = IntegrationMessage.objects.filter(payload__document=doc.pk).first()
    assert client.get(detail + f"?xml={msg.pk}")["Content-Type"].startswith("application/xml")

    tab = client.get(reverse("property-contract-detail", args=[contract.pk]) + "?tab=documents").content.decode()
    assert "Письмо о сверке расчётов" in tab
    obj = doc.property_object
    assert "Письмо о сверке расчётов" in client.get(reverse("property-object-detail", args=[obj.pk]) + "?tab=files").content.decode()

    sed_url = reverse("property-sed")
    sed_page = client.get(sed_url)
    assert sed_page.status_code == 200
    out_total = IntegrationMessage.objects.filter(endpoint__code=sed.ENDPOINT_CODE, status=IntegrationMessage.Status.SENT).count()
    assert out_total > 1 and sed_page.context["stats"]["sent"] == out_total
    client.post(sed_url, {"action": "demo_incoming"})
    incoming = PropertyDocument.objects.filter(subsystem=demo, direction="in").first()
    assert incoming is not None
    inc_url = reverse("property-document-detail", args=[incoming.pk])
    client.post(inc_url, {"action": "assign", "assignee": user.pk, "due_date": (timezone.localdate() + timedelta(days=5)).isoformat()})
    client.post(inc_url, {"action": "execute", "note": "Исполнено"})
    incoming.refresh_from_db()
    assert incoming.status == PropertyDocument.Status.EXECUTED
    assert client.get(reverse("property-document-routes")).status_code == 200
    assert client.post(reverse("property-document-routes"), {"name": "М", "user_1": user.pk}).status_code == 403
    assert client.post(sed_url, {"action": "settings"}).status_code == 403


def test_routes_and_settings_admin(client, demo, monkeypatch):
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda user: False)
    admin = login(client, "prop_admin")
    lawyer = User.objects.get(username="prop_legal")
    url = reverse("property-document-routes")
    client.post(url, {"name": "Письма за подписью директора", "step_1": "Юрист", "user_1": lawyer.pk,
                      "step_2": "Директор", "user_2": admin.pk})
    route = pd.routes(demo).get(name="Письма за подписью директора")
    assert [s["name"] for s in route.steps] == ["Юрист", "Директор"]
    doc = pd.create_document(demo, admin, direction="out", category="letter", title="По маршруту", file_name="a.txt",
                             content=b"a", route=route)
    steps = pd.start_approval(doc, admin)
    assert [s.approver_id for s in steps] == [lawyer.pk, admin.pk]
    r = client.post(reverse("property-sed"), {
        "action": "settings", "is_active": "on", "transport": "emulator", "folder": sed.get_endpoint(demo).config["folder"],
        "org_name": "ДМСиГЗ", "org_uid": "dms-krd", "peer_name": "СЭД администрации", "default_assignee": lawyer.pk,
        "service_user": admin.pk, "max_retries": 4,
    })
    assert r.status_code == 302
    ep = sed.get_endpoint(demo)
    assert ep.config["default_assignee"] == lawyer.pk and ep.config["org_uid"] == "dms-krd" and ep.max_retries == 4


def test_access_rights(client, demo):
    login(client, "prop_finance")
    assert client.get(reverse("property-documents")).status_code == 403
    login(client, "prop_lease")
    assert client.get(reverse("property-documents")).status_code == 200
    doc = PropertyDocument.objects.filter(subsystem=demo).first()
    r = client.post(reverse("property-document-detail", args=[doc.pk]), {"action": "decide", "decision": "approve"}, follow=True)
    assert "не находится на согласовании" in r.content.decode()


def test_sed_exchange_command(demo, lawyer, capsys):
    ep = sed.get_endpoint(demo)
    ep.config["default_assignee"] = lawyer.pk
    ep.save()
    sed.demo_incoming(demo, days=-1)
    call_command("property_sed_exchange", "--overdue")
    out = capsys.readouterr().out
    assert "входящих 1" in out and "напоминаний о просрочке 1" in out
    assert Notification.objects.filter(user=lawyer, title__startswith="Просрочено").exists()

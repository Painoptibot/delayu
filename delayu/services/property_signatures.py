"""Электронная подпись документов контура: разбор CAdES, проверка на сервере, штамп «Документ подписан ЭП».

Встроенная проверка выполняет RSA и ECDSA средствами `cryptography`. Подписи по ГОСТ Р 34.10-2012
проверяются сертифицированным СКЗИ (КриптоПро CSP) командой из параметра DELAYU_KEP_VERIFY_CMD,
например ["/opt/cprocsp/bin/amd64/cryptcp", "-vsignf", "-dir", "{dir}", "-f", "{sig}", "{file}", "-nochain"].
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from asn1crypto import cms, tsp
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone

from delayu.models import DocumentSignature, PropertyDocument

HASHES = {
    "sha1": (hashlib.sha1, hashes.SHA1),
    "sha256": (hashlib.sha256, hashes.SHA256),
    "sha384": (hashlib.sha384, hashes.SHA384),
    "sha512": (hashlib.sha512, hashes.SHA512),
}
GOST_DIGESTS = {
    "1.2.643.7.1.1.2.2": "ГОСТ Р 34.11-2012 (256 бит)",
    "1.2.643.7.1.1.2.3": "ГОСТ Р 34.11-2012 (512 бит)",
    "1.2.643.2.2.9": "ГОСТ Р 34.11-94",
}
GOST_KEYS = ("1.2.643.7.1.1.1.1", "1.2.643.7.1.1.1.2", "1.2.643.2.2.19")
OID_INN = "1.2.643.3.131.1.1"
OID_INNLE = "1.2.643.100.4"
OID_OGRN = "1.2.643.100.1"
OID_OGRNIP = "1.2.643.100.5"
OID_SNILS = "1.2.643.100.3"
OID_SIGN_TOOL = "1.2.643.100.111"
OID_TIMESTAMP = "1.2.840.113549.1.9.16.2.14"
GOST_NO_CSP = ("Подпись по ГОСТ Р 34.10-2012: математическая проверка выполняется СКЗИ КриптоПро CSP на сервере "
               "(параметр DELAYU_KEP_VERIFY_CMD не задан)")


class SignatureError(ValueError):
    pass


def decode_signature(raw: bytes) -> bytes:
    """DER, PEM или base64 (так подпись отдаёт КриптоПро ЭЦП Browser plug-in) — в DER."""
    data = raw.strip()
    if not data:
        raise SignatureError("Файл подписи пуст")
    if data[:1] == b"\x30":
        return data
    if data.startswith(b"-----BEGIN"):
        data = b"".join(line for line in data.splitlines() if line and not line.startswith(b"-----"))
    try:
        der = base64.b64decode(b"".join(data.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SignatureError("Файл подписи не является подписью CMS (DER, PEM или base64)") from exc
    if der[:1] != b"\x30":
        raise SignatureError("Файл подписи не является подписью CMS")
    return der


def _name_value(name: x509.Name, oid: str) -> str:
    for attr in name:
        if attr.oid.dotted_string == oid:
            return str(attr.value).strip()
    return ""


def cert_info(cert: x509.Certificate) -> dict:
    s = cert.subject
    cn = _name_value(s, "2.5.4.3")
    fio = " ".join(v for v in (_name_value(s, "2.5.4.4"), _name_value(s, "2.5.4.42")) if v)
    return {
        "signer_name": fio or cn,
        "signer_title": _name_value(s, "2.5.4.12"),
        "signer_org": _name_value(s, "2.5.4.10") or (cn if fio else ""),
        "signer_inn": _name_value(s, OID_INNLE) or _name_value(s, OID_INN),
        "signer_ogrn": _name_value(s, OID_OGRN) or _name_value(s, OID_OGRNIP),
        "signer_snils": _name_value(s, OID_SNILS),
        "cert_serial": format(cert.serial_number, "X"),
        "cert_issuer": _name_value(cert.issuer, "2.5.4.3") or cert.issuer.rfc4514_string()[:500],
        "cert_valid_from": cert.not_valid_before_utc,
        "cert_valid_to": cert.not_valid_after_utc,
    }


def _trusted_roots() -> list[x509.Certificate]:
    folder = getattr(settings, "DELAYU_KEP_TRUSTED_ROOTS", "")
    if not folder or not Path(folder).is_dir():
        return []
    roots = []
    for p in sorted(Path(folder).iterdir()):
        if p.suffix.lower() not in (".cer", ".crt", ".pem", ".der"):
            continue
        raw = p.read_bytes()
        try:
            roots.append(x509.load_pem_x509_certificate(raw) if b"-----BEGIN" in raw else x509.load_der_x509_certificate(raw))
        except ValueError:
            continue
    return roots


def _check_chain(cert: x509.Certificate, pool: list[x509.Certificate], roots: list[x509.Certificate]) -> tuple[bool, str]:
    current, seen = cert, 0
    candidates = pool + roots
    while seen < 8:
        seen += 1
        if any(current == r for r in roots):
            return True, "Цепочка сертификатов построена до доверенного УЦ"
        issuer = next((c for c in candidates if c.subject == current.issuer and c != current), None)
        if issuer is None:
            if current.subject == current.issuer and any(current.subject == r.subject for r in roots):
                return True, "Цепочка сертификатов построена до доверенного УЦ"
            return False, f"Не найден сертификат издателя «{_name_value(current.issuer, '2.5.4.3') or current.issuer.rfc4514_string()}»"
        try:
            current.verify_directly_issued_by(issuer)
        except (ValueError, TypeError, InvalidSignature):
            return False, "Подпись сертификата издателем неверна"
        current = issuer
    return False, "Слишком длинная цепочка сертификатов"


def _verify_raw(cert: x509.Certificate, sig_algo: str, digest: str, signature: bytes, data: bytes) -> None:
    key = cert.public_key()
    hcls = HASHES[digest][1]()
    if isinstance(key, rsa.RSAPublicKey):
        pad = padding.PSS(mgf=padding.MGF1(hcls), salt_length=padding.PSS.AUTO) if sig_algo == "rsassa_pss" else padding.PKCS1v15()
        key.verify(signature, data, pad, hcls)
    elif isinstance(key, ec.EllipticCurvePublicKey):
        key.verify(signature, data, ec.ECDSA(hcls))
    else:
        raise SignatureError("Алгоритм ключа не поддерживается встроенной проверкой")


def _external_verify(content: bytes, der: bytes) -> tuple[str, str]:
    cmd = getattr(settings, "DELAYU_KEP_VERIFY_CMD", None)
    if not cmd:
        return "", ""
    with tempfile.TemporaryDirectory() as tmp:
        file_path = Path(tmp) / "document.bin"
        sig_path = Path(tmp) / "document.bin.sig"
        file_path.write_bytes(content)
        sig_path.write_bytes(der)
        args = [str(a).format(dir=tmp, file=file_path, sig=sig_path) for a in cmd]
        try:
            proc = subprocess.run(args, capture_output=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return DocumentSignature.Status.UNVERIFIED, f"СКЗИ недоступно: {exc}"
    out = (proc.stdout + proc.stderr).decode("utf-8", "replace").strip()[-1500:]
    if proc.returncode == 0:
        return DocumentSignature.Status.VALID, f"Проверено СКЗИ: {out}" if out else "Проверено СКЗИ"
    return DocumentSignature.Status.INVALID, f"СКЗИ: код {proc.returncode}. {out}"


def verify_cades(content: bytes, raw_signature: bytes, *, at: datetime | None = None) -> dict:
    """Проверка подписи CAdES-BES/-T. Возвращает поля для DocumentSignature и протокол."""
    der = decode_signature(raw_signature)
    try:
        info = cms.ContentInfo.load(der)
        if info["content_type"].native != "signed_data":
            raise SignatureError("Файл не содержит подписанных данных (SignedData)")
        sd = info["content"]
        signer = sd["signer_infos"][0]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        if isinstance(exc, SignatureError):
            raise
        raise SignatureError(f"Структура подписи CMS повреждена: {exc}") from exc

    log: list[str] = []
    result: dict = {"format": "CAdES-BES", "backend": "builtin", "content_sha256": hashlib.sha256(content).hexdigest()}
    embedded = sd["encap_content_info"]["content"].native
    if embedded is not None:
        if embedded != content:
            result.update(status=DocumentSignature.Status.INVALID, message="Присоединённая подпись относится к другому документу")
            return result
        log.append("Подпись присоединённая, содержимое совпадает с файлом")
    else:
        log.append("Подпись открепленная")

    certs = [x509.load_der_x509_certificate(c.chosen.dump()) for c in sd["certificates"] or [] if c.name == "certificate"]
    sid = signer["sid"]
    cert = None
    if sid.name == "issuer_and_serial_number":
        serial = sid.chosen["serial_number"].native
        cert = next((c for c in certs if c.serial_number == serial), None)
    else:
        ski = sid.chosen.native
        for c in certs:
            try:
                if c.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value.digest == ski:
                    cert = c
            except x509.ExtensionNotFound:
                continue
    if cert is None:
        result.update(status=DocumentSignature.Status.INVALID, message="В подписи нет сертификата подписанта")
        return result
    result.update(cert_info(cert))

    digest_oid = signer["digest_algorithm"]["algorithm"].dotted
    digest = signer["digest_algorithm"]["algorithm"].native
    sig_algo = signer["signature_algorithm"]["algorithm"].native
    key_oid = cert.public_key_algorithm_oid.dotted_string if hasattr(cert, "public_key_algorithm_oid") else ""
    is_gost = digest_oid in GOST_DIGESTS or key_oid in GOST_KEYS
    result["algorithm"] = GOST_DIGESTS.get(digest_oid) or f"{sig_algo} / {digest}"

    attrs = {a["type"].native: a["values"][0] for a in signer["signed_attrs"]} if signer["signed_attrs"] else {}
    signing_time = attrs.get("signing_time")
    if signing_time is not None:
        result["signing_time"] = signing_time.native
    for a in signer["unsigned_attrs"] or []:
        if a["type"].dotted == OID_TIMESTAMP:
            result["format"] = "CAdES-T"
            try:
                tst = a["values"][0]["content"]["encap_content_info"]["content"].parsed
                result["signing_time"] = tsp.TSTInfo.load(tst.dump())["gen_time"].native
                log.append(f"Штамп времени: {result['signing_time']:%d.%m.%Y %H:%M:%S} UTC")
            except (ValueError, KeyError, TypeError):
                log.append("Штамп времени не разобран")
    if is_gost:
        result["algorithm"] = (result["algorithm"] + ", ГОСТ Р 34.10-2012") if digest_oid in GOST_DIGESTS else "ГОСТ Р 34.10-2012"

    moment = result.get("signing_time") or at or timezone.now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    if not (cert.not_valid_before_utc <= moment <= cert.not_valid_after_utc):
        result.update(status=DocumentSignature.Status.INVALID,
                      message="\n".join([*log, f"Сертификат не действовал на {moment:%d.%m.%Y %H:%M} UTC"]))
        return result
    log.append(f"Сертификат действовал на {moment:%d.%m.%Y %H:%M} UTC")
    try:
        cert.extensions.get_extension_for_oid(x509.ObjectIdentifier(OID_SIGN_TOOL))
        log.append("Сертификат содержит сведения о СКЗИ владельца (квалифицированный)")
    except x509.ExtensionNotFound:
        log.append("Сертификат не содержит признаков квалифицированного (нет subjectSignTool)")

    if is_gost:
        status, text = _external_verify(content, der)
        if not status:
            result.update(status=DocumentSignature.Status.UNVERIFIED, backend="",
                          message="\n".join([*log, GOST_NO_CSP]))
            return result
        result.update(status=status, backend="cryptopro", message="\n".join([*log, text]))
        return result

    if digest not in HASHES:
        result.update(status=DocumentSignature.Status.UNVERIFIED, message="\n".join([*log, f"Алгоритм хэширования {digest} не поддерживается"]))
        return result
    hashed = HASHES[digest][0](content).digest()
    try:
        if attrs:
            if attrs.get("message_digest") is None or attrs["message_digest"].native != hashed:
                result.update(status=DocumentSignature.Status.INVALID,
                              message="\n".join([*log, "Хэш файла не совпадает с подписанным: документ изменён после подписания"]))
                return result
            signed_bytes = b"\x31" + signer["signed_attrs"].dump()[1:]
        else:
            signed_bytes = content
        _verify_raw(cert, sig_algo, digest, signer["signature"].native, signed_bytes)
    except InvalidSignature:
        result.update(status=DocumentSignature.Status.INVALID, message="\n".join([*log, "Значение подписи неверно"]))
        return result
    except SignatureError as exc:
        result.update(status=DocumentSignature.Status.UNVERIFIED, message="\n".join([*log, str(exc)]))
        return result
    log.append("Хэш документа совпадает, значение подписи верно")

    roots = _trusted_roots()
    if roots:
        ok, text = _check_chain(cert, certs, roots)
        log.append(text)
        if not ok:
            result.update(status=DocumentSignature.Status.INVALID, message="\n".join(log))
            return result
    else:
        log.append("Цепочка сертификатов не проверялась: не задан перечень доверенных УЦ (DELAYU_KEP_TRUSTED_ROOTS)")
    result.update(status=DocumentSignature.Status.VALID, message="\n".join(log))
    return result


def _file_bytes(doc: PropertyDocument) -> bytes:
    if not doc.file_id:
        raise SignatureError("У документа нет файла для подписи")
    with doc.file.file.open("rb") as fh:
        return fh.read()


def attach_signature(doc: PropertyDocument, raw_signature: bytes, user, *, filename: str = "") -> DocumentSignature:
    content = _file_bytes(doc)
    der = decode_signature(raw_signature)
    data = verify_cades(content, der)
    sig = DocumentSignature(document=doc, file=doc.file, uploaded_by=user, checked_at=timezone.now(),
                            **{k: v for k, v in data.items() if k in _SIG_FIELDS})
    name = filename or f"{Path(doc.file.file.name).name}.sig"
    if not name.lower().endswith((".sig", ".sgn", ".p7s")):
        name += ".sig"
    sig.signature.save(name, ContentFile(der), save=False)
    sig.save()
    if sig.status == DocumentSignature.Status.VALID:
        type(doc.file).objects.filter(pk=doc.file_id).update(is_signed=True, signature_meta={
            "format": sig.format, "signer": sig.signer_name, "serial": sig.cert_serial,
            "signing_time": sig.signing_time.isoformat() if sig.signing_time else "",
        })
    return sig


def recheck(sig: DocumentSignature) -> DocumentSignature:
    doc = sig.document
    if sig.file_id == doc.file_id:
        content = _file_bytes(doc)
    elif sig.file_id:
        with sig.file.file.open("rb") as fh:
            content = fh.read()
    else:
        raise SignatureError("Подписанный файл удалён")
    with sig.signature.open("rb") as fh:
        data = verify_cades(content, fh.read())
    for k, v in data.items():
        if k in _SIG_FIELDS:
            setattr(sig, k, v)
    sig.checked_at = timezone.now()
    sig.save()
    return sig


_SIG_FIELDS = {f.name for f in DocumentSignature._meta.get_fields() if getattr(f, "concrete", False)} - {"id", "document", "file"}


def stamp_lines(sig: DocumentSignature) -> list[str]:
    lines = [
        f"Сертификат: {sig.cert_serial}",
        f"Владелец: {sig.signer_name}" + (f", {sig.signer_title}" if sig.signer_title else ""),
    ]
    if sig.cert_valid_from and sig.cert_valid_to:
        lines.append(f"Действителен с {timezone.localtime(sig.cert_valid_from):%d.%m.%Y} по {timezone.localtime(sig.cert_valid_to):%d.%m.%Y}")
    if sig.signing_time:
        lines.append(f"Подписан: {timezone.localtime(sig.signing_time):%d.%m.%Y %H:%M}")
    return lines


def _add_stamp(document, sig: DocumentSignature) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    document.add_paragraph()
    table = document.add_table(rows=1, cols=1)
    cell = table.rows[0].cells[0]
    borders = OxmlElement("w:tcBorders")
    for edge in ("top", "left", "bottom", "right"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "12")
        el.set(qn("w:color"), "1F3864")
        borders.append(el)
    cell._tc.get_or_add_tcPr().append(borders)
    head = cell.paragraphs[0]
    head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = head.add_run("ДОКУМЕНТ ПОДПИСАН\nЭЛЕКТРОННОЙ ПОДПИСЬЮ")
    run.bold = True
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
    for line in stamp_lines(sig):
        p = cell.add_paragraph()
        r = p.add_run(line)
        r.font.size = Pt(8)
        r.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)


def stamped_copy(doc: PropertyDocument) -> tuple[bytes, str]:
    """DOCX со штампом каждой верной подписи; для прочих форматов — лист визуализации подписей."""
    from docx import Document

    sigs = list(doc.signatures.filter(status=DocumentSignature.Status.VALID, file_id=doc.file_id))
    if not sigs:
        raise SignatureError("У текущей версии файла нет верных подписей")
    content = _file_bytes(doc)
    name = Path(doc.file.file.name).name
    if name.lower().endswith(".docx"):
        document = Document(io.BytesIO(content))
        out_name = name[:-5] + "_ЭП.docx"
    else:
        document = Document()
        document.add_heading("Лист визуализации электронной подписи", level=1)
        document.add_paragraph(f"Документ: {doc.title}")
        document.add_paragraph(f"Файл: {name}, SHA-256 {hashlib.sha256(content).hexdigest()}")
        if doc.reg_number:
            document.add_paragraph(f"Регистрационный номер: {doc.reg_number} от {doc.reg_date:%d.%m.%Y}")
        out_name = Path(name).stem + "_ЭП.docx"
    for sig in sigs:
        _add_stamp(document, sig)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue(), out_name


def signature_policy_note() -> str:
    if getattr(settings, "DELAYU_KEP_VERIFY_CMD", None):
        return "ГОСТ-подписи проверяются СКЗИ КриптоПро CSP на сервере."
    return "Для проверки подписей по ГОСТ Р 34.10-2012 на сервере нужен КриптоПро CSP (параметр DELAYU_KEP_VERIFY_CMD)."


__all__ = [
    "SignatureError",
    "attach_signature",
    "cert_info",
    "decode_signature",
    "recheck",
    "signature_policy_note",
    "stamp_lines",
    "stamped_copy",
    "verify_cades",
]

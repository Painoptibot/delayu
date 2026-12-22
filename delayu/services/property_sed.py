"""Обмен документами контура с СЭД по ГОСТ Р 53898-2013 (транспортные пакеты xdms 2.2).

Пакеты «Документ», «Уведомление», «Квитанция» передаются через каталоги обмена (как у шлюза МЭДО):
`to_sed` — исходящие пакеты контура, `from_sed` — пакеты от СЭД. Журнал, повторы и ошибки ведутся
в IntegrationMessage коннектора `property-sed`. Режим `emulator` подключает встроенный эмулятор СЭД,
который регистрирует документы, присылает уведомления и входящие пакеты.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

from defusedxml import ElementTree as SafeET
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from delayu.models import (
    Correspondence,
    DocumentFile,
    DocumentSignature,
    IntegrationEndpoint,
    IntegrationMessage,
    LeaseContract,
    PropertyDocument,
    PropertySubject,
)

NS = "http://www.infpres.com/IEDMS"
PROTOCOL = "gost-r-53898-2013"
VERSION = "2.2"
ENDPOINT_CODE = "property-sed"

DOCUMENT = "Документ"
NOTIFICATION = "Уведомление"
ACK = "Квитанция"

REGISTERED = "Зарегистрирован"
REFUSED = "Отказано в регистрации"
EXECUTOR = "Назначен исполнитель"
REPORT = "Доклад направлен"
NOTIFICATION_TAGS = {REGISTERED: "documentAccepted", REFUSED: "documentRefused", EXECUTOR: "executorAssigned", REPORT: "reportSent"}

ET.register_namespace("xdms", NS)


class SedError(ValueError):
    pass


def q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


def _el(parent, tag: str, text=None, **attrs):
    e = ET.SubElement(parent, q(tag), {q(k): str(v) for k, v in attrs.items() if v is not None})
    if text is not None:
        e.text = str(text)
    return e


def _now() -> str:
    return timezone.localtime().isoformat(timespec="seconds")


def _root(packet_type: str, uid: str, org_uid: str, org_name: str) -> tuple[ET.Element, ET.Element]:
    root = ET.Element(q("communication"), {q("version"): VERSION})
    header = _el(root, "header", type=packet_type, uid=uid, created=_now())
    _el(_el(header, "source", uid=org_uid), "organization", org_name)
    return root, header


def _bytes(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _num(parent, number: str, day: date | None):
    num = _el(parent, "num")
    _el(num, "number", number)
    _el(num, "date", day.isoformat() if day else "")
    return num


def build_document(*, uid: str, org_uid: str, org_name: str, peer_name: str, doc_uid: str, kind: str, number: str,
                   day: date | None, annotation: str, signatory: str = "", files: list[dict] | None = None,
                   deadline: date | None = None, packet_uid: str | None = None) -> tuple[str, bytes]:
    packet_uid = packet_uid or str(uuid.uuid4())
    root, _ = _root(DOCUMENT, packet_uid, org_uid, org_name)
    d = _el(root, "document", uid=doc_uid, id=uid)
    _el(d, "kind", kind)
    _num(d, number, day)
    _el(_el(_el(d, "addressees"), "addressee"), "organization", peer_name)
    _el(d, "pages", 1)
    _el(d, "annotation", annotation)
    if signatory:
        _el(_el(_el(d, "signatories"), "signatory"), "person", signatory)
    if deadline:
        _el(d, "deadline", deadline.isoformat())
    fs = _el(root, "files")
    for i, f in enumerate(files or [], start=1):
        fe = _el(fs, "file", localId=i, localName=f["name"])
        _el(fe, "group", f.get("group", "Текст документа"))
        _el(fe, "description", f.get("description", ""))
        for s in f.get("eds", []):
            _el(fe, "eds", base64.b64encode(s["data"]).decode(), localName=s["name"])
        _el(fe, "data", base64.b64encode(f["data"]).decode())
    return packet_uid, _bytes(root)


def build_notification(*, org_uid: str, org_name: str, kind: str, foundation_uid: str, foundation_number: str = "",
                       foundation_date: date | None = None, number: str = "", day: date | None = None, text: str = "",
                       executor: str = "", deadline: date | None = None) -> tuple[str, bytes]:
    packet_uid = str(uuid.uuid4())
    root, _ = _root(NOTIFICATION, packet_uid, org_uid, org_name)
    n = _el(root, "notification", type=kind, uid=str(uuid.uuid4()))
    body = _el(n, NOTIFICATION_TAGS[kind])
    _el(body, "time", _now())
    fnd = _el(body, "foundation", uid=foundation_uid)
    _num(fnd, foundation_number, foundation_date)
    if kind == REGISTERED:
        _num(body, number, day)
    elif kind == REFUSED:
        _el(body, "reason", text)
    elif kind == EXECUTOR:
        _el(_el(body, "executor"), "person", executor)
        if deadline:
            _el(body, "deadline", deadline.isoformat())
    elif kind == REPORT:
        _el(body, "report", text)
        if number:
            _num(body, number, day)
    return packet_uid, _bytes(root)


def build_ack(*, org_uid: str, org_name: str, acked_uid: str, accepted: bool, comment: str = "") -> tuple[str, bytes]:
    packet_uid = str(uuid.uuid4())
    root, _ = _root(ACK, packet_uid, org_uid, org_name)
    a = _el(root, "acknowledgment", uid=acked_uid)
    _el(a, "time", _now())
    _el(a, "accepted", "true" if accepted else "false")
    if comment:
        _el(a, "comment", comment)
    return packet_uid, _bytes(root)


def _text(el, path: str) -> str:
    found = el.find(path.replace("x:", f"{{{NS}}}")) if el is not None else None
    return (found.text or "").strip() if found is not None and found.text else ""


def _attr(el, name: str) -> str:
    return (el.get(q(name)) or el.get(name) or "").strip() if el is not None else ""


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def _parse_num(el) -> dict:
    return {"number": _text(el, "x:num/x:number"), "date": _date(_text(el, "x:num/x:date"))}


def parse_packet(raw: bytes) -> dict:
    try:
        root = SafeET.fromstring(raw)
    except Exception as exc:
        raise SedError(f"Пакет не является корректным XML: {exc}") from exc
    if root.tag != q("communication"):
        raise SedError("Корневой элемент пакета должен быть xdms:communication")
    header = root.find(q("header"))
    if header is None:
        raise SedError("В пакете нет заголовка xdms:header")
    out = {
        "version": _attr(root, "version"), "type": _attr(header, "type"), "uid": _attr(header, "uid"),
        "created": _attr(header, "created"), "source_uid": _attr(header.find(q("source")), "uid"),
        "source": _text(header, "x:source/x:organization"),
    }
    if not out["uid"]:
        raise SedError("В заголовке пакета нет идентификатора uid")
    if out["type"] == DOCUMENT:
        d = root.find(q("document"))
        if d is None:
            raise SedError("В пакете «Документ» нет элемента xdms:document")
        files = []
        for fe in root.findall(f"{q('files')}/{q('file')}"):
            try:
                data = base64.b64decode(_text(fe, "x:data"), validate=True)
            except (binascii.Error, ValueError) as exc:
                raise SedError(f"Файл «{_attr(fe, 'localName')}» повреждён: неверный base64") from exc
            eds = []
            for se in fe.findall(q("eds")):
                try:
                    eds.append({"name": _attr(se, "localName") or "signature.sig", "data": base64.b64decode((se.text or "").strip())})
                except (binascii.Error, ValueError):
                    continue
            files.append({"name": _attr(fe, "localName") or f"file{len(files) + 1}", "group": _text(fe, "x:group"),
                          "data": data, "eds": eds})
        out["document"] = {
            "uid": _attr(d, "uid"), "kind": _text(d, "x:kind"), **_parse_num(d), "annotation": _text(d, "x:annotation"),
            "signatory": _text(d, "x:signatories/x:signatory/x:person"), "deadline": _date(_text(d, "x:deadline")),
        }
        out["files"] = files
    elif out["type"] == NOTIFICATION:
        n = root.find(q("notification"))
        if n is None:
            raise SedError("В пакете «Уведомление» нет элемента xdms:notification")
        kind = _attr(n, "type")
        tag = NOTIFICATION_TAGS.get(kind)
        body = n.find(q(tag)) if tag else None
        if body is None:
            raise SedError(f"Неизвестный вид уведомления «{kind}»")
        fnd = body.find(q("foundation"))
        out["notification"] = {
            "kind": kind, "foundation_uid": _attr(fnd, "uid"), **_parse_num(body), "time": _text(body, "x:time"),
            "reason": _text(body, "x:reason"), "report": _text(body, "x:report"),
            "executor": _text(body, "x:executor/x:person"), "deadline": _date(_text(body, "x:deadline")),
        }
    elif out["type"] == ACK:
        a = root.find(q("acknowledgment"))
        if a is None:
            raise SedError("В пакете «Квитанция» нет элемента xdms:acknowledgment")
        out["ack"] = {"uid": _attr(a, "uid"), "accepted": _text(a, "x:accepted").lower() == "true",
                      "comment": _text(a, "x:comment"), "time": _text(a, "x:time")}
    else:
        raise SedError(f"Неизвестный тип пакета «{out['type']}»")
    return out


class FolderTransport:
    """Каталоги обмена: to_sed — исходящие пакеты, from_sed — входящие (обработанные — в processed, ошибочные — в error)."""

    def __init__(self, base: Path):
        self.base = Path(base)
        self.out_dir = self.base / "to_sed"
        self.in_dir = self.base / "from_sed"
        for p in (self.out_dir, self.in_dir, self.in_dir / "processed", self.in_dir / "error"):
            p.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _write(folder: Path, uid: str, data: bytes) -> Path:
        name = f"{timezone.now():%Y%m%d%H%M%S%f}_{uid}.xml"
        tmp = folder / (name + ".part")
        tmp.write_bytes(data)
        target = folder / name
        tmp.replace(target)
        return target

    def put(self, uid: str, data: bytes) -> Path:
        return self._write(self.out_dir, uid, data)

    def fetch(self) -> list[Path]:
        return sorted(p for p in self.in_dir.glob("*.xml") if p.is_file())

    def done(self, path: Path, ok: bool) -> None:
        target = self.in_dir / ("processed" if ok else "error") / path.name
        path.replace(target)


class SedEmulator:
    """Эмулятор СЭД администрации: читает to_sed, регистрирует документы, отвечает квитанциями и уведомлениями."""

    org_uid = "00000000-0000-0000-0000-00000000e5ed"

    def __init__(self, base: Path, peer_name: str = "СЭД администрации (эмулятор)"):
        self.t = FolderTransport(base)
        self.peer_name = peer_name
        self.archive = self.t.out_dir / "accepted"
        self.archive.mkdir(exist_ok=True)
        self.state_path = self.t.base / "emulator.json"

    def _state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        return {"seq": 0, "registered": {}}

    def _save(self, state: dict) -> None:
        self.state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    def _reply(self, data: tuple[str, bytes]) -> None:
        self.t._write(self.t.in_dir, data[0], data[1])

    def process(self) -> dict:
        state = self._state()
        stats = {"documents": 0, "refused": 0, "notifications": 0, "acks": 0}
        for path in sorted(self.t.out_dir.glob("*.xml")):
            try:
                pkt = parse_packet(path.read_bytes())
            except SedError:
                path.replace(self.archive / (path.name + ".bad"))
                continue
            base = {"org_uid": self.org_uid, "org_name": self.peer_name}
            if pkt["type"] != ACK:
                self._reply(build_ack(**base, acked_uid=pkt["uid"], accepted=True))
            if pkt["type"] == DOCUMENT:
                d = pkt["document"]
                fnd = {"foundation_uid": d["uid"], "foundation_number": d["number"], "foundation_date": d["date"]}
                if not pkt["files"]:
                    self._reply(build_notification(**base, kind=REFUSED, **fnd, text="В пакете нет файла документа"))
                    stats["refused"] += 1
                elif not d["number"]:
                    self._reply(build_notification(**base, kind=REFUSED, **fnd, text="Не указан регистрационный номер отправителя"))
                    stats["refused"] += 1
                elif d["uid"] in state["registered"]:
                    reg = state["registered"][d["uid"]]
                    self._reply(build_notification(**base, kind=REGISTERED, **fnd, number=reg["number"], day=_date(reg["date"])))
                else:
                    state["seq"] += 1
                    number = f"{state['seq']}-СЭД/{timezone.localdate():%y}"
                    state["registered"][d["uid"]] = {"number": number, "date": timezone.localdate().isoformat()}
                    self._reply(build_notification(**base, kind=REGISTERED, **fnd, number=number, day=timezone.localdate()))
                    stats["documents"] += 1
            elif pkt["type"] == NOTIFICATION:
                stats["notifications"] += 1
            else:
                stats["acks"] += 1
            path.replace(self.archive / path.name)
        self._save(state)
        return stats

    def emit_incoming(self, *, kind: str, number: str, day: date, annotation: str, files: list[dict],
                      signatory: str = "", deadline: date | None = None, sender: str | None = None) -> str:
        doc_uid = str(uuid.uuid4())
        packet_uid, data = build_document(uid=doc_uid, org_uid=self.org_uid, org_name=sender or self.peer_name,
                                          peer_name="Департамент муниципальной собственности и городских земель",
                                          doc_uid=doc_uid, kind=kind, number=number, day=day, annotation=annotation,
                                          signatory=signatory, files=files, deadline=deadline)
        self.t._write(self.t.in_dir, packet_uid, data)
        return doc_uid


def default_config(subsystem) -> dict:
    return {
        "protocol": PROTOCOL,
        "transport": "emulator",
        "folder": str(Path(settings.MEDIA_ROOT) / "sed" / subsystem.code),
        "org_uid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"delayu:{subsystem.code}")),
        "org_name": "Департамент муниципальной собственности и городских земель",
        "peer_name": "СЭД администрации (эмулятор)",
        "default_assignee": None,
        "service_user": None,
    }


def get_endpoint(subsystem) -> IntegrationEndpoint:
    ep, created = IntegrationEndpoint.objects.get_or_create(
        subsystem=subsystem, code=ENDPOINT_CODE,
        defaults={"name": "СЭД администрации (ГОСТ Р 53898-2013)", "endpoint_type": IntegrationEndpoint.EndpointType.GATEWAY,
                  "config": default_config(subsystem), "max_retries": 5,
                  "description": "Обмен документами контура «Имущество» с СЭД: пакеты «Документ», «Уведомление», «Квитанция»."},
    )
    if not created:
        cfg = {**default_config(subsystem), **(ep.config or {})}
        if cfg != ep.config:
            ep.config = cfg
            ep.save(update_fields=["config"])
    return ep


def transport(ep: IntegrationEndpoint) -> FolderTransport:
    return FolderTransport(Path(ep.config["folder"]))


def emulator(ep: IntegrationEndpoint) -> SedEmulator | None:
    if ep.config.get("transport") != "emulator":
        return None
    return SedEmulator(Path(ep.config["folder"]), ep.config.get("peer_name") or "СЭД администрации (эмулятор)")


def _org(ep) -> dict:
    return {"org_uid": ep.config["org_uid"], "org_name": ep.config["org_name"]}


def enqueue(ep, packet: str, uid: str, data: bytes, *, document: PropertyDocument | None = None, note: str = "") -> IntegrationMessage:
    return IntegrationMessage.objects.create(
        endpoint=ep, direction=IntegrationMessage.Direction.OUT, status=IntegrationMessage.Status.PENDING, external_id=uid,
        payload={"protocol": PROTOCOL, "packet": packet, "uid": uid, "document": document.pk if document else None,
                 "note": note, "xml": data.decode("utf-8")},
    )


def _doc_files(doc: PropertyDocument) -> list[dict]:
    files = []
    for f in [doc.file, *doc.attachments.all()]:
        if f is None:
            continue
        with f.file.open("rb") as fh:
            data = fh.read()
        eds = []
        if f.pk == doc.file_id:
            for s in doc.signatures.filter(status=DocumentSignature.Status.VALID, file_id=f.pk):
                with s.signature.open("rb") as sh:
                    eds.append({"name": Path(s.signature.name).name, "data": sh.read()})
        files.append({"name": Path(f.file.name).name, "data": data, "eds": eds,
                      "group": "Текст документа" if f.pk == doc.file_id else "Приложение"})
    return files


@transaction.atomic
def queue_document(doc: PropertyDocument, user) -> IntegrationMessage:
    if doc.direction == PropertyDocument.Direction.IN:
        raise SedError("Входящий документ в СЭД не направляется")
    if not doc.correspondence_id:
        raise SedError("Перед передачей в СЭД документ регистрируется в контуре")
    if not doc.file_id:
        raise SedError("У документа нет файла")
    if doc.sed_status in (PropertyDocument.SedStatus.QUEUED, PropertyDocument.SedStatus.SENT,
                          PropertyDocument.SedStatus.DELIVERED, PropertyDocument.SedStatus.REGISTERED):
        raise SedError(f"Документ уже передан в СЭД: {doc.get_sed_status_display().lower()}")
    ep = get_endpoint(doc.subsystem)
    if not ep.is_active:
        raise SedError("Коннектор СЭД отключён")
    author = (user.get_full_name() or user.get_username()) if user else ""
    uid, data = build_document(uid=str(doc.pk), **_org(ep), peer_name=ep.config.get("peer_name", ""), doc_uid=str(doc.sed_uid),
                               kind=doc.get_category_display(), number=doc.reg_number, day=doc.reg_date,
                               annotation=doc.title + (f". {doc.summary}" if doc.summary else ""), signatory=author,
                               files=_doc_files(doc))
    msg = enqueue(ep, DOCUMENT, uid, data, document=doc)
    doc.sed_status = PropertyDocument.SedStatus.QUEUED
    doc.sed_note = ""
    doc.sed_updated_at = timezone.now()
    doc.save(update_fields=["sed_status", "sed_note", "sed_updated_at"])
    return msg


def queue_execution_report(doc: PropertyDocument, user) -> IntegrationMessage:
    ep = get_endpoint(doc.subsystem)
    uid, data = build_notification(**_org(ep), kind=REPORT, foundation_uid=str(doc.sed_uid), foundation_number=doc.ext_number,
                                   foundation_date=doc.ext_date, number=doc.reg_number, day=doc.reg_date, text=doc.execution_note)
    return enqueue(ep, NOTIFICATION, uid, data, document=doc, note=REPORT)


def _set_doc(doc_id, **fields) -> None:
    if doc_id:
        PropertyDocument.objects.filter(pk=doc_id).update(sed_updated_at=timezone.now(), **fields)


def process_message(message: IntegrationMessage) -> IntegrationMessage:
    """Передача исходящего пакета в каталог обмена; вызывается и из общей очереди интеграций."""
    ep = message.endpoint
    doc_id = message.payload.get("document")
    is_doc = message.payload.get("packet") == DOCUMENT
    if message.retry_count >= ep.max_retries:
        message.status = IntegrationMessage.Status.DEAD_LETTER
        message.error_text = message.error_text or "Превышено число повторов"
        message.save(update_fields=["status", "error_text"])
        if is_doc:
            _set_doc(doc_id, sed_status=PropertyDocument.SedStatus.ERROR, sed_note=message.error_text[:500])
        return message
    message.retry_count += 1
    try:
        transport(ep).put(message.external_id, message.payload["xml"].encode("utf-8"))
    except (OSError, KeyError) as exc:
        message.status = (IntegrationMessage.Status.DEAD_LETTER if message.retry_count >= ep.max_retries
                          else IntegrationMessage.Status.FAILED)
        message.error_text = f"Каталог обмена недоступен: {exc}"[:2000]
        message.save()
        if is_doc:
            _set_doc(doc_id, sed_status=PropertyDocument.SedStatus.ERROR, sed_note=message.error_text[:500])
        return message
    message.status = IntegrationMessage.Status.SENT
    message.error_text = ""
    message.processed_at = timezone.now()
    message.save()
    if is_doc:
        _set_doc(doc_id, sed_status=PropertyDocument.SedStatus.SENT, sed_note="")
    return message


def send_pending(ep) -> dict:
    stats = {"sent": 0, "failed": 0}
    qs = ep.messages.filter(direction=IntegrationMessage.Direction.OUT,
                            status__in=(IntegrationMessage.Status.PENDING, IntegrationMessage.Status.FAILED)).order_by("created_at", "pk")
    for msg in qs:
        process_message(msg)
        stats["sent" if msg.status == IntegrationMessage.Status.SENT else "failed"] += 1
    return stats


def _service_user(ep, user=None):
    User = get_user_model()
    return (user or User.objects.filter(pk=ep.config.get("service_user"), is_active=True).first()
            or User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first())


_CONTRACT_RE = re.compile(r"договор\w*(?:\s+\w+){0,3}?\s+№\s*([\w./-]+)", re.IGNORECASE)
_INN_RE = re.compile(r"ИНН\s*:?\s*(\d{10}|\d{12})\b")
_CATEGORY_BY_LABEL = {label.lower(): value for value, label in PropertyDocument.Category.choices}
_KIND_HINTS = (("заявлен", "application"), ("запрос", "request"), ("обращен", "appeal"), ("постановлен", "order"),
               ("распоряжен", "order"), ("уведомлен", "notice"), ("претенз", "claim"), ("договор", "contract"))


def _category(kind: str) -> str:
    k = (kind or "").strip().lower()
    if k in _CATEGORY_BY_LABEL:
        return _CATEGORY_BY_LABEL[k]
    return next((v for hint, v in _KIND_HINTS if hint in k), PropertyDocument.Category.LETTER)


def _links(subsystem, text: str) -> dict:
    links = {}
    m = _CONTRACT_RE.search(text or "")
    if m:
        contract = LeaseContract.objects.filter(subsystem=subsystem, number=m.group(1).rstrip(".,")).first()
        if contract:
            links["contract"] = contract
    m = _INN_RE.search(text or "")
    if m and "contract" not in links:
        subject = PropertySubject.objects.filter(subsystem=subsystem, inn=m.group(1)).first()
        if subject:
            links["subject"] = subject
    return links


def _as_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError):
        return uuid.uuid5(uuid.NAMESPACE_URL, f"sed:{value}")


def _incoming(ep, pkt: dict, user) -> tuple[PropertyDocument, bool]:
    from delayu.services import property_docs

    d = pkt["document"]
    doc_uid = _as_uuid(d["uid"])
    existing = PropertyDocument.objects.filter(sed_uid=doc_uid).first()
    if existing is not None:
        return existing, False
    if not pkt["files"]:
        raise SedError("Во входящем пакете нет файла документа")
    subsystem = ep.subsystem
    links = _links(subsystem, d["annotation"])
    User = get_user_model()
    assignee = User.objects.filter(pk=ep.config.get("default_assignee"), is_active=True).first()
    main, *extra = pkt["files"]
    with transaction.atomic():
        doc = property_docs.create_document(
            subsystem, user, direction=PropertyDocument.Direction.IN, category=_category(d["kind"]),
            title=(d["annotation"] or d["kind"] or "Документ из СЭД")[:500], summary=d["annotation"],
            counterparty=pkt["source"], file_name=main["name"], content=main["data"], ext_number=d["number"],
            ext_date=d["date"], due_date=d["deadline"], **links,
        )
        doc.sed_uid = doc_uid
        doc.sed_status = PropertyDocument.SedStatus.REGISTERED
        doc.sed_number = d["number"]
        doc.sed_date = d["date"]
        doc.sed_updated_at = timezone.now()
        doc.save(update_fields=["sed_uid", "sed_status", "sed_number", "sed_date", "sed_updated_at"])
        for f in extra:
            doc.attachments.add(property_docs.store_file(subsystem, user, title=f"Приложение: {f['name']}", name=f["name"],
                                                         content=f["data"], doc_type=DocumentFile.DocType.ATTACHMENT))
        for s in main["eds"]:
            from delayu.services.property_signatures import (
                SignatureError,
                attach_signature,
            )

            try:
                attach_signature(doc, s["data"], user, filename=s["name"])
            except SignatureError:
                continue
        property_docs.register(doc, user)
        if assignee is not None:
            property_docs.assign(doc, user, assignee=assignee, due_date=d["deadline"],
                                 comment=f"Поступил из СЭД: {pkt['source']}, № {d['number']}")
    return doc, True


def _handle(ep, pkt: dict, user, stats: dict) -> None:
    org = _org(ep)
    if pkt["type"] == ACK:
        a = pkt["ack"]
        msg = ep.messages.filter(direction=IntegrationMessage.Direction.OUT, external_id=a["uid"]).first()
        if msg is None:
            return
        msg.payload = {**msg.payload, "ack": {"accepted": a["accepted"], "comment": a["comment"], "time": a["time"]}}
        msg.save(update_fields=["payload"])
        doc_id = msg.payload.get("document")
        if msg.payload.get("packet") == DOCUMENT and doc_id:
            if a["accepted"]:
                PropertyDocument.objects.filter(pk=doc_id, sed_status=PropertyDocument.SedStatus.SENT).update(
                    sed_status=PropertyDocument.SedStatus.DELIVERED, sed_updated_at=timezone.now())
            else:
                _set_doc(doc_id, sed_status=PropertyDocument.SedStatus.ERROR, sed_note=f"Пакет не принят СЭД: {a['comment']}"[:500])
        stats["acks"] += 1
        return
    enqueue(ep, ACK, *build_ack(**org, acked_uid=pkt["uid"], accepted=True))
    if pkt["type"] == NOTIFICATION:
        n = pkt["notification"]
        doc = PropertyDocument.objects.filter(sed_uid=_as_uuid(n["foundation_uid"])).first()
        if doc is None:
            raise SedError(f"Уведомление «{n['kind']}» относится к неизвестному документу {n['foundation_uid']}")
        if n["kind"] == REGISTERED:
            doc.sed_status, doc.sed_number, doc.sed_date = PropertyDocument.SedStatus.REGISTERED, n["number"], n["date"]
            doc.sed_note = ""
            if doc.status == PropertyDocument.Status.REGISTERED:
                doc.status = PropertyDocument.Status.SENT
            if doc.correspondence_id:
                Correspondence.objects.filter(pk=doc.correspondence_id).update(status=Correspondence.Status.SENT)
            stats["registered"] += 1
        elif n["kind"] == REFUSED:
            doc.sed_status = PropertyDocument.SedStatus.REFUSED
            doc.sed_note = f"Отказано в регистрации: {n['reason']}"[:500]
            stats["refused"] += 1
        elif n["kind"] == EXECUTOR:
            doc.sed_note = f"Назначен исполнитель: {n['executor']}" + (f", срок {n['deadline']:%d.%m.%Y}" if n["deadline"] else "")
        elif n["kind"] == REPORT:
            doc.sed_note = f"Доклад об исполнении: {n['report']}"[:500]
        doc.sed_updated_at = timezone.now()
        doc.save()
        return
    doc, created = _incoming(ep, pkt, user)
    if created:
        stats["incoming"] += 1
    d = pkt["document"]
    enqueue(ep, NOTIFICATION, *build_notification(**org, kind=REGISTERED, foundation_uid=d["uid"], foundation_number=d["number"],
                                                  foundation_date=d["date"], number=doc.reg_number, day=doc.reg_date),
            document=doc, note=REGISTERED)
    if created and doc.assignee_id:
        enqueue(ep, NOTIFICATION, *build_notification(**org, kind=EXECUTOR, foundation_uid=d["uid"], foundation_number=d["number"],
                                                      foundation_date=d["date"], executor=str(doc.assignee.get_full_name() or doc.assignee),
                                                      deadline=doc.due_date), document=doc, note=EXECUTOR)


def receive(ep, user=None) -> dict:
    stats = {"received": 0, "acks": 0, "registered": 0, "refused": 0, "incoming": 0, "errors": 0}
    user = _service_user(ep, user)
    t = transport(ep)
    for path in t.fetch():
        raw = path.read_bytes()
        msg = IntegrationMessage(endpoint=ep, direction=IntegrationMessage.Direction.IN, status=IntegrationMessage.Status.RECEIVED,
                                 payload={"protocol": PROTOCOL, "file": path.name}, processed_at=timezone.now())
        try:
            pkt = parse_packet(raw)
            msg.external_id = pkt["uid"][:128]
            msg.payload.update({"packet": pkt["type"], "uid": pkt["uid"], "source": pkt["source"]})
            if pkt["type"] == DOCUMENT:
                msg.payload.update({"number": pkt["document"]["number"], "annotation": pkt["document"]["annotation"][:300]})
            elif pkt["type"] == NOTIFICATION:
                msg.payload.update({"note": pkt["notification"]["kind"], "foundation": pkt["notification"]["foundation_uid"]})
            if user is None:
                raise SedError("Не задан служебный пользователь обмена")
            with transaction.atomic():
                _handle(ep, pkt, user, stats)
            ok = True
        except (SedError, ValueError) as exc:
            msg.status = IntegrationMessage.Status.FAILED
            msg.error_text = str(exc)[:2000]
            stats["errors"] += 1
            uid = msg.payload.get("uid")
            if uid and msg.payload.get("packet") != ACK:
                enqueue(ep, ACK, *build_ack(**_org(ep), acked_uid=uid, accepted=False, comment=str(exc)[:500]))
            ok = False
        if len(raw) < 200_000:
            msg.payload["xml"] = raw.decode("utf-8", "replace")
        msg.save()
        t.done(path, ok)
        stats["received"] += 1
    return stats


def exchange(subsystem, user=None) -> dict:
    """Цикл обмена: отправка очереди, (эмулятор), приём пакетов, отправка ответов."""
    ep = get_endpoint(subsystem)
    if not ep.is_active:
        raise SedError("Коннектор СЭД отключён")
    out = send_pending(ep)
    try:
        emu = emulator(ep)
        if emu is not None:
            emu.process()
        stats = receive(ep, user)
        replies = send_pending(ep)
        if emu is not None:
            emu.process()
    except OSError as exc:
        raise SedError(f"Каталог обмена недоступен: {exc}") from exc
    stats["sent"] = out["sent"] + replies["sent"]
    stats["failed"] = out["failed"] + replies["failed"]
    return stats


def journal(subsystem, params=None):
    params = params or {}
    qs = IntegrationMessage.objects.filter(endpoint__subsystem=subsystem, endpoint__code=ENDPOINT_CODE)
    if params.get("direction"):
        qs = qs.filter(direction=params["direction"])
    if params.get("status"):
        qs = qs.filter(status=params["status"])
    if params.get("packet"):
        qs = qs.filter(payload__packet=params["packet"])
    return qs.order_by("-created_at", "-pk")


def overdue_incoming(subsystem, today: date | None = None):
    today = today or timezone.localdate()
    return PropertyDocument.objects.filter(subsystem=subsystem, direction=PropertyDocument.Direction.IN,
                                           status__in=PropertyDocument.OPEN_IN, due_date__lt=today)


def retry(message: IntegrationMessage) -> IntegrationMessage:
    if message.status not in (IntegrationMessage.Status.FAILED, IntegrationMessage.Status.DEAD_LETTER):
        raise SedError("Повтор возможен только для сообщения с ошибкой")
    message.retry_count = 0
    message.status = IntegrationMessage.Status.PENDING
    message.save(update_fields=["retry_count", "status"])
    return process_message(message)


def demo_incoming(subsystem, *, contract: LeaseContract | None = None, days: int = 10) -> str:
    """Входящий пакет от эмулятора СЭД (для демонстрации и проверок)."""
    ep = get_endpoint(subsystem)
    emu = emulator(ep)
    if emu is None:
        raise SedError("Коннектор СЭД работает не в режиме эмулятора")
    from docx import Document

    text = (f"Заявление арендатора о предоставлении сведений о задолженности по договору аренды № {contract.number}"
            if contract else "Запрос администрации о предоставлении сведений по объектам казны")
    buf = io.BytesIO()
    d = Document()
    d.add_paragraph(text)
    d.add_paragraph(f"Дата: {timezone.localdate():%d.%m.%Y}")
    d.save(buf)
    stamp = datetime.now().strftime("%H%M%S")  # noqa: DTZ005
    return emu.emit_incoming(kind="Заявление" if contract else "Запрос", number=f"ВХ-{stamp}", day=timezone.localdate(),
                             annotation=text, files=[{"name": "zayavlenie.docx", "data": buf.getvalue()}],
                             signatory="Синтетический заявитель", deadline=timezone.localdate() + timedelta(days=days))

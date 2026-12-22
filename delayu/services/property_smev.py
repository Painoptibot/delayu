"""Обмен через СМЭВ 3 для контура «АИС Имущество».

Запрос оформляется в формате интеграционного интерфейса «Адаптера СМЭВ»
(ClientMessage → ответ QueryResult), бизнес-содержимое кладётся в
MessagePrimaryContent. Транспорт выбирается в настройках подсистемы:
эмулятор, каталоги обмена адаптера или HTTP-интерфейс адаптера. Ответы всех
транспортов разбираются одинаково и сопоставляются с запросом по clientId.
"""

from __future__ import annotations

import hashlib
import re
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from defusedxml import ElementTree as SafeET
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from lxml import etree

from delayu.models import DocumentFile
from delayu.models_property_integrations import (
    PropertyExchange,
    PropertyIntegrationSettings,
)

ADAPTER_NS = "urn://x-artefacts-smev-gov-ru/services/service-adapter/types"
_T = f"{{{ADAPTER_NS}}}"
HTTP_TIMEOUT = 25
MAX_FETCH = 200


class SmevError(Exception):
    pass


def settings_for(subsystem) -> PropertyIntegrationSettings:
    cfg, _ = PropertyIntegrationSettings.objects.get_or_create(subsystem=subsystem)
    return cfg


def _sub(parent, tag: str, text: str | None = None):
    el = etree.SubElement(parent, _T + tag)
    if text is not None:
        el.text = text
    return el


def envelope(cfg: PropertyIntegrationSettings, client_id: str, content: etree._Element) -> str:
    root = etree.Element(_T + "ClientMessage", nsmap={"tns": ADAPTER_NS})
    _sub(root, "itSystem", cfg.mnemonic or "DELAYU_PROPERTY")
    msg = _sub(root, "RequestMessage")
    meta = _sub(msg, "RequestMetadata")
    _sub(meta, "clientId", client_id)
    if cfg.test_mode:
        _sub(meta, "testMessage", "true")
    primary = _sub(_sub(_sub(msg, "RequestContent"), "content"), "MessagePrimaryContent")
    primary.append(content)
    return etree.tostring(root, encoding="unicode", pretty_print=True)


def response_envelope(reply_to: str, content: etree._Element | None = None, *, code: str = "",
                      description: str = "") -> str:
    """Ответ в формате адаптера: содержимое либо статус отказа."""
    root = etree.Element(_T + "QueryResult", nsmap={"tns": ADAPTER_NS})
    smev = _sub(root, "smevMetadata")
    _sub(smev, "MessageId", str(uuid.uuid4()))
    msg = _sub(root, "Message")
    meta = _sub(msg, "ResponseMetadata")
    _sub(meta, "clientId", str(uuid.uuid4()))
    _sub(meta, "replyToClientId", reply_to)
    body = _sub(msg, "ResponseContent")
    if content is not None:
        _sub(_sub(body, "content"), "MessagePrimaryContent").append(content)
    else:
        status = _sub(body, "status")
        _sub(status, "code", code or "FAILURE")
        _sub(status, "description", description)
    return etree.tostring(root, encoding="unicode", pretty_print=True)


@dataclass
class Reply:
    reply_to: str
    xml: str
    content: object | None  # ElementTree.Element бизнес-ответа
    code: str = ""
    description: str = ""


def parse_reply(xml: str) -> Reply:
    try:
        root = SafeET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except Exception as exc:
        raise SmevError(f"Ответ не разбирается как XML: {exc}") from exc
    reply_to = root.find(f".//{_T}replyToClientId")
    if reply_to is None or not (reply_to.text or "").strip():
        raise SmevError("В ответе нет replyToClientId")
    primary = root.find(f".//{_T}MessagePrimaryContent")
    content = next(iter(primary), None) if primary is not None else None
    code = root.findtext(f".//{_T}status/{_T}code") or ""
    description = root.findtext(f".//{_T}status/{_T}description") or ""
    return Reply(reply_to.text.strip(), xml, content, code, description)


# --- транспорты -------------------------------------------------------------------------------

class Transport:
    code = ""

    def __init__(self, cfg: PropertyIntegrationSettings):
        self.cfg = cfg

    def send(self, exchange: PropertyExchange) -> None:
        raise NotImplementedError

    def fetch(self) -> list[str]:
        raise NotImplementedError


class EmulatorTransport(Transport):
    """Отвечает сразу при следующем опросе: ответ строит эмулятор ведомства."""

    code = PropertyIntegrationSettings.Transport.EMULATOR

    def send(self, exchange):
        return None

    def fetch(self):
        from delayu.services import property_emulators

        pending = PropertyExchange.objects.filter(
            subsystem=self.cfg.subsystem, transport=self.code, status=PropertyExchange.Status.SENT,
        ).order_by("pk")[:MAX_FETCH]
        return [property_emulators.respond(ex) for ex in pending]


class FilesTransport(Transport):
    """Каталоги адаптера: запросы кладутся в out, ответы забираются из in."""

    code = PropertyIntegrationSettings.Transport.FILES

    def _dir(self, name: str) -> Path:
        if not self.cfg.adapter_dir:
            raise SmevError("Не указан каталог обмена адаптера СМЭВ")
        path = Path(self.cfg.adapter_dir) / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def send(self, exchange):
        target = self._dir("out") / f"{exchange.message_id}.xml"
        tmp = target.with_suffix(".tmp")
        tmp.write_text(exchange.request_xml, encoding="utf-8")
        tmp.replace(target)

    def fetch(self):
        inbox = self._dir("in")
        done = self._dir("in/processed")
        result = []
        for path in sorted(inbox.glob("*.xml"))[:MAX_FETCH]:
            result.append(path.read_text(encoding="utf-8"))
            path.replace(done / path.name)
        return result


class HttpTransport(Transport):
    """HTTP-интерфейс адаптера: POST /send — запрос, POST /get — очередной ответ."""

    code = PropertyIntegrationSettings.Transport.HTTP

    def _post(self, path: str, body: str) -> str:
        if not self.cfg.adapter_url:
            raise SmevError("Не указан адрес адаптера СМЭВ")
        url = self.cfg.adapter_url.rstrip("/") + path
        req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/xml; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise SmevError(f"Адаптер СМЭВ ответил HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SmevError(f"Адаптер СМЭВ недоступен: {exc}") from exc

    def send(self, exchange):
        self._post("/send", exchange.request_xml)

    def fetch(self):
        root = etree.Element(_T + "MessageQuery", nsmap={"tns": ADAPTER_NS})
        _sub(root, "itSystem", self.cfg.mnemonic or "DELAYU_PROPERTY")
        query = etree.tostring(root, encoding="unicode")
        result = []
        for _ in range(MAX_FETCH):
            body = self._post("/get", query)
            if "replyToClientId" not in body:
                break
            result.append(body)
        return result


TRANSPORTS = {t.code: t for t in (EmulatorTransport, FilesTransport, HttpTransport)}


def transport_for(cfg: PropertyIntegrationSettings) -> Transport:
    return TRANSPORTS[cfg.transport](cfg)


# --- отправка и приём ------------------------------------------------------------------------

def send(subsystem, service: str, content: etree._Element, *, key: str = "", author=None, obj=None, subject=None,
         accruals=None) -> PropertyExchange:
    cfg = settings_for(subsystem)
    client_id = str(uuid.uuid4())
    exchange = PropertyExchange.objects.create(
        subsystem=subsystem, service=service, key=key[:64], object=obj, subject=subject, author=author,
        message_id=client_id, transport=cfg.transport, request_xml=envelope(cfg, client_id, content),
    )
    if accruals:
        exchange.accruals.set(accruals)
    try:
        transport_for(cfg).send(exchange)
    except SmevError as exc:
        exchange.status = PropertyExchange.Status.ERROR
        exchange.error = str(exc)
        exchange.save(update_fields=["status", "error"])
    return exchange


def resend(exchange: PropertyExchange) -> PropertyExchange:
    if exchange.status != PropertyExchange.Status.ERROR or exchange.response_xml:
        raise SmevError("Повторить можно только запрос, который не удалось отправить")
    cfg = settings_for(exchange.subsystem)
    exchange.transport = cfg.transport
    exchange.attempts += 1
    try:
        transport_for(cfg).send(exchange)
    except SmevError as exc:
        exchange.error = str(exc)
        exchange.save(update_fields=["transport", "attempts", "error"])
        return exchange
    exchange.status = PropertyExchange.Status.SENT
    exchange.error = ""
    exchange.save(update_fields=["transport", "attempts", "status", "error"])
    return exchange


Handler = Callable[[PropertyExchange, Reply], None]


def _handlers() -> dict[str, Handler]:
    from delayu.services import property_egrn, property_egrul, property_gisgmp, property_persons

    return {
        PropertyExchange.Service.EGRN: property_egrn.handle_reply,
        PropertyExchange.Service.EGRUL: property_egrul.handle_reply,
        PropertyExchange.Service.GISGMP_CHARGES: property_gisgmp.handle_charges_reply,
        PropertyExchange.Service.GISGMP_PAYMENTS: property_gisgmp.handle_payments_reply,
        **dict.fromkeys(property_persons.SERVICES, property_persons.handle_reply),
    }


def accept(subsystem, xml: str) -> PropertyExchange | None:
    """Принимает один ответ: находит запрос, сохраняет ответ, передаёт обработчику сервиса."""
    reply = parse_reply(xml)
    with transaction.atomic():
        exchange = (PropertyExchange.objects.select_for_update()
                    .filter(subsystem=subsystem, message_id=reply.reply_to).first())
        if exchange is None or exchange.status != PropertyExchange.Status.SENT:
            return None
        exchange.response_xml = xml
        exchange.answered_at = timezone.now()
        if reply.content is None:
            exchange.status = PropertyExchange.Status.REJECTED
            exchange.error = f"{reply.code}: {reply.description}".strip(": ")
            exchange.save()
            return exchange
        exchange.status = PropertyExchange.Status.ANSWERED
        try:
            _handlers()[exchange.service](exchange, reply)
        except SmevError as exc:
            exchange.status = PropertyExchange.Status.ERROR
            exchange.error = str(exc)
        exchange.save()
    return exchange


def poll(subsystem) -> dict:
    """Забирает ответы транспорта подсистемы; ошибки разбора не останавливают приём."""
    cfg = settings_for(subsystem)
    stats = {"received": 0, "matched": 0, "errors": []}
    try:
        replies = transport_for(cfg).fetch()
    except SmevError as exc:
        stats["errors"].append(str(exc))
        return stats
    for xml in replies:
        stats["received"] += 1
        try:
            if accept(subsystem, xml) is not None:
                stats["matched"] += 1
        except SmevError as exc:
            stats["errors"].append(str(exc))
    return stats


def send_and_poll(subsystem, *args, **kwargs) -> PropertyExchange:
    """Отправка; на эмуляторе ответ забирается сразу, чтобы пользователь его увидел."""
    exchange = send(subsystem, *args, **kwargs)
    if exchange.transport == PropertyIntegrationSettings.Transport.EMULATOR and exchange.status == PropertyExchange.Status.SENT:
        poll(subsystem)
        exchange.refresh_from_db()
    return exchange


def store_response(exchange: PropertyExchange, user, title: str) -> DocumentFile:
    """Ответ ведомства — в реестр документов: им подтверждается внесённое изменение."""
    content = exchange.response_xml.encode("utf-8")
    doc = DocumentFile(subsystem=exchange.subsystem, title=title[:255], doc_type=DocumentFile.DocType.INCOMING,
                       content_sha256=hashlib.sha256(content).hexdigest(), uploaded_by=user)
    key = re.sub(r"[^\w-]+", "-", exchange.key) or "msg"
    doc.file.save(f"{exchange.service}_{key}_{exchange.pk}.xml", ContentFile(content), save=False)
    doc.save()
    return doc


def close_reviewed(exchange: PropertyExchange, *, user) -> None:
    """Ответ просмотрен, вносить нечего."""
    if exchange.status != PropertyExchange.Status.ANSWERED:
        raise SmevError("Ответ уже обработан")
    exchange.status = PropertyExchange.Status.APPLIED
    exchange.applied_by = user
    exchange.applied_at = timezone.now()
    exchange.result = {**exchange.result, "applied": []}
    exchange.save(update_fields=["status", "applied_by", "applied_at", "result"])


def parse_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def pretty(xml: str) -> str:
    if not xml:
        return ""
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=True)
        return etree.tostring(etree.fromstring(xml.encode("utf-8"), parser), encoding="unicode", pretty_print=True)
    except etree.XMLSyntaxError:
        return xml


def local(el) -> str:
    """Локальное имя элемента без пространства имён."""
    return el.tag.rsplit("}", 1)[-1]


def find(el, name: str):
    """Первый потомок с локальным именем name (без учёта пространства имён)."""
    for child in el.iter():
        if local(child) == name:
            return child
    return None


def findall(el, name: str) -> list:
    return [child for child in el.iter() if local(child) == name]


def text(el, name: str, default: str = "") -> str:
    found = find(el, name)
    return (found.text or "").strip() if found is not None and found.text else default

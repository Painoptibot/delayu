"""Сведения о лицах и электронная почта через СМЭВ: МВД, ЗАГС, СФР, витрина ЕГРН о правах лица, Госпочта.

Запросы идут через тот же транспорт и журнал обмена, что ЕГРН и ЕГРЮЛ. Эмулятор отвечает по данным контура
с детерминированными вариантами (от хеша ключа), чтобы на демо проверялись все ветви: паспорт недействителен,
лицо умерло, СНИЛС расходится с карточкой, письмо не вручено.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone
from lxml import etree

from delayu.models_property import PropertyObject, PropertyRight, PropertySubject
from delayu.models_property_integrations import PropertyExchange
from delayu.services.property_smev import (
    Reply,
    SmevError,
    find,
    findall,
    local,
    send_and_poll,
    text,
)

NS = "urn://delayu/property/persons/1.0"
S = PropertyExchange.Service
SERVICES = (S.MVD_PASSPORT, S.ZAGS_DEATH, S.SFR_SNILS, S.EGRN_RIGHTS, S.GOSPOCHTA)
PERSON_ONLY = (S.MVD_PASSPORT, S.ZAGS_DEATH, S.SFR_SNILS)


class PersonsError(ValueError):
    pass


def _h(key: str) -> int:
    return int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)


def _q(tag: str):
    return f"{{{NS}}}{tag}"


def _person(root, subject: PropertySubject):
    parts = subject.name.split()
    el = etree.SubElement(root, _q("person"))
    for tag, value in (("lastName", parts[0] if parts else ""), ("firstName", parts[1] if len(parts) > 1 else ""),
                       ("middleName", " ".join(parts[2:])), ("inn", subject.inn), ("snils", subject.snils)):
        etree.SubElement(el, _q(tag)).text = value
    return el


def snils_checksum(digits: str) -> str:
    total = sum(int(d) * (9 - i) for i, d in enumerate(digits[:9]))
    if total > 101:
        total %= 101
    return "00" if total in (100, 101) else f"{total:02d}"


def format_snils(digits: str) -> str:
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:9]} {digits[9:11]}"


def request(subject: PropertySubject, service: str, *, author=None, passport: str = "",
            document_title: str = "") -> PropertyExchange:
    if service not in SERVICES:
        raise PersonsError("Неизвестный сервис")
    if service in PERSON_ONLY and subject.kind != PropertySubject.Kind.PERSON:
        raise PersonsError("Сведения МВД, ЗАГС и СФР запрашиваются только по физическому лицу")
    root = etree.Element(_q("Request"), nsmap={"p": NS})
    etree.SubElement(root, _q("service")).text = service
    _person(root, subject)
    key = subject.inn or subject.snils or f"subject-{subject.pk}"
    if service == S.MVD_PASSPORT:
        passport = "".join(ch for ch in passport if ch.isdigit())
        if len(passport) != 10:
            raise PersonsError("Серия и номер паспорта — 10 цифр")
        etree.SubElement(root, _q("passport")).text = passport
        key = passport
    elif service == S.EGRN_RIGHTS and not (subject.inn or subject.snils):
        raise PersonsError("Для запроса в витрину нужен ИНН или СНИЛС")
    elif service == S.GOSPOCHTA:
        if not document_title:
            raise PersonsError("Укажите отправляемый документ")
        etree.SubElement(root, _q("document")).text = document_title
        etree.SubElement(root, _q("address")).text = subject.postal_address or subject.legal_address
    return send_and_poll(subject.subsystem, service, root, key=key, author=author, subject=subject)


# --- эмулятор --------------------------------------------------------------------------------------

def _el(parent, tag, value=None, **attrs):
    el = etree.SubElement(parent, tag, {k: str(v) for k, v in attrs.items() if v not in (None, "")})
    if value not in (None, ""):
        el.text = str(value)
    return el


def emulate(exchange: PropertyExchange, request_el) -> etree._Element:
    service = text(request_el, "service")
    h = _h(exchange.key)
    today = timezone.localdate()
    subject = exchange.subject
    root = etree.Element("Response", service=service)
    if service == S.MVD_PASSPORT:
        valid = h % 7 != 0
        _el(root, "valid", "true" if valid else "false")
        if not valid:
            _el(root, "reason", "Паспорт значится в списке недействительных (утрачен)")
    elif service == S.ZAGS_DEATH:
        dead = "умерш" in (subject.name.lower() if subject else "") or h % 5 == 0
        _el(root, "found", "true" if dead else "false")
        if dead:
            _el(root, "deathDate", (today - timedelta(days=200 + h % 900)).isoformat())
            _el(root, "actNumber", f"1702301{h % 10**5:05d}")
            _el(root, "office", "Отдел ЗАГС Прикубанского внутригородского округа г. Краснодара")
    elif service == S.SFR_SNILS:
        digits = f"{(h % 899999999) + 100000000:09d}"
        _el(root, "snils", format_snils(digits + snils_checksum(digits)))
    elif service == S.EGRN_RIGHTS:
        rights = PropertyRight.objects.filter(holder=subject, date_to__isnull=True).select_related("object") if subject else []
        for right in rights:
            _el(root, "right", cadastral=right.object.cadastral_number, kind=right.get_kind_display(),
                date=right.date_from.isoformat(), address=right.object.address)
        if subject is not None and subject.kind == PropertySubject.Kind.PERSON and h % 3:
            _el(root, "right", cadastral=f"23:43:{h % 10**7:07d}:{h % 997}", kind="Собственность",
                date=(today - timedelta(days=h % 5000)).isoformat(), address="г. Краснодар, ул. Звёздная, д. 4, кв. 17")
    elif service == S.GOSPOCHTA:
        delivered = h % 4 != 0
        _el(root, "status", "delivered" if delivered else "not_delivered")
        _el(root, "date", today.isoformat())
        _el(root, "trackId", f"80{h % 10**12:012d}")
    return root


# --- разбор ответа ------------------------------------------------------------------------------

def handle_reply(exchange: PropertyExchange, reply: Reply) -> None:
    content = reply.content
    if local(content) == "error":
        exchange.status = PropertyExchange.Status.REJECTED
        exchange.error = text(content, "message") or "Ведомство не предоставило сведения"
        return
    service = exchange.service
    result: dict = {}
    if service == S.MVD_PASSPORT:
        if find(content, "valid") is None:
            raise SmevError("В ответе МВД нет признака действительности")
        result = {"valid": text(content, "valid") == "true", "reason": text(content, "reason")}
    elif service == S.ZAGS_DEATH:
        result = {"found": text(content, "found") == "true", "death_date": text(content, "deathDate"),
                  "act_number": text(content, "actNumber"), "office": text(content, "office")}
    elif service == S.SFR_SNILS:
        result = {"snils": text(content, "snils")}
        current = exchange.subject.snils if exchange.subject_id else ""
        if result["snils"] and result["snils"] != current:
            exchange.diff = [{"field": "snils", "label": "СНИЛС", "card": current, "source": result["snils"]}]
    elif service == S.EGRN_RIGHTS:
        result = {"rights": [{k: r.get(k) or "" for k in ("cadastral", "kind", "date", "address")}
                             for r in findall(content, "right")]}
        known = set(PropertyObject.objects.filter(subsystem=exchange.subsystem)
                    .values_list("cadastral_number", flat=True))
        for r in result["rights"]:
            r["in_registry"] = r["cadastral"] in known
    elif service == S.GOSPOCHTA:
        result = {"delivered": text(content, "status") == "delivered", "date": text(content, "date"),
                  "track": text(content, "trackId")}
    else:
        raise SmevError(f"Нет обработчика для {service}")
    exchange.result = result


@transaction.atomic
def apply_snils(exchange: PropertyExchange, *, user) -> PropertySubject:
    from delayu.services.property_objects import save_subject

    exchange = PropertyExchange.objects.select_for_update().get(pk=exchange.pk)
    if exchange.service != S.SFR_SNILS or exchange.status != PropertyExchange.Status.ANSWERED or not exchange.diff:
        raise PersonsError("Вносить нечего")
    subject = exchange.subject
    subject.snils = exchange.result["snils"]
    save_subject(subject, author=user, note=f"СНИЛС по ответу СФР, сообщение {exchange.message_id}")
    exchange.status, exchange.applied_by, exchange.applied_at = PropertyExchange.Status.APPLIED, user, timezone.now()
    exchange.save(update_fields=["status", "applied_by", "applied_at"])
    return subject


def death_of(subject: PropertySubject) -> date | None:
    """Дата смерти по последнему ответу ЗАГС, если есть."""
    ex = (PropertyExchange.objects.filter(subject=subject, service=S.ZAGS_DEATH,
                                          status__in=(PropertyExchange.Status.ANSWERED, PropertyExchange.Status.APPLIED))
          .order_by("-pk").first())
    if ex is None or not ex.result.get("found"):
        return None
    return date.fromisoformat(ex.result["death_date"])

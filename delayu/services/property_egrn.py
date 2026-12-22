"""Росреестр: запрос выписки из ЕГРН об объекте, сравнение с карточкой, актуализация.

Запрос и разбор ответа сделаны по структуре выписки ЕГРН об объекте недвижимости
(extract_about_property_*: cad_number, area, readable_address, cost, right_records,
restrict_records). Разбор идёт по локальным именам элементов, поэтому версия XSD
вида сведений меняется без переделки сравнения и актуализации.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from lxml import etree

from delayu.models_property import (
    PropertyBasisDocument,
    PropertyObject,
    PropertyRight,
    PropertyValue,
)
from delayu.models_property_integrations import PropertyExchange
from delayu.services import property_history
from delayu.services.property_objects import change_object
from delayu.services.property_payments import settings_for as payment_settings
from delayu.services.property_smev import (
    Reply,
    SmevError,
    find,
    findall,
    local,
    parse_date,
    send_and_poll,
    store_response,
    text,
)

REQUEST_NS = "urn://delayu/property/egrn-request/1.0"
CAD_RE = re.compile(r"^\d{2}:\d{2}:\d{6,7}:\d{1,10}$")
SERVICE = PropertyExchange.Service.EGRN

RIGHT_KINDS = {
    "собственность": PropertyRight.Kind.OWNERSHIP,
    "оперативное управление": PropertyRight.Kind.OPERATIVE,
    "хозяйственное ведение": PropertyRight.Kind.ECONOMIC,
    "постоянное (бессрочное) пользование": PropertyRight.Kind.PERMANENT_USE,
    "общая долевая собственность": PropertyRight.Kind.COMMON_SHARE,
}
APPLICABLE = ("area", "address", "purpose", "cadastral_value", "rights")
LABELS = {
    "area": "Площадь, кв. м",
    "address": "Адрес (местоположение)",
    "purpose": "Назначение / разрешённое использование",
    "cadastral_value": "Кадастровая стоимость, руб.",
    "rights": "Регистрация прав в ЕГРН",
    "encumbrances": "Ограничения (обременения) в ЕГРН",
    "kind": "Вид объекта",
}


class EgrnError(ValueError):
    pass


def valid_cadastral(number: str) -> bool:
    return bool(CAD_RE.match((number or "").strip()))


def build_request(subsystem, cad_number: str) -> etree._Element:
    cfg = payment_settings(subsystem)
    root = etree.Element(f"{{{REQUEST_NS}}}ExtractRequest", nsmap={"req": REQUEST_NS})
    etree.SubElement(root, f"{{{REQUEST_NS}}}requestType").text = "extract_about_property"
    etree.SubElement(root, f"{{{REQUEST_NS}}}cadastralNumber").text = cad_number
    declarant = etree.SubElement(root, f"{{{REQUEST_NS}}}declarant")
    etree.SubElement(declarant, f"{{{REQUEST_NS}}}name").text = cfg.payee_name or str(subsystem)
    etree.SubElement(declarant, f"{{{REQUEST_NS}}}inn").text = cfg.payee_inn
    return root


def request_extract(obj: PropertyObject, *, author=None) -> PropertyExchange:
    if not valid_cadastral(obj.cadastral_number):
        raise EgrnError(f"{obj.reg_number}: нет кадастрового номера или он записан не по формату 23:43:0000000:0")
    return send_and_poll(obj.subsystem, SERVICE, build_request(obj.subsystem, obj.cadastral_number.strip()),
                         key=obj.cadastral_number.strip(), author=author, obj=obj)


def request_many(objects, *, author=None) -> dict:
    result = {"sent": [], "skipped": []}
    for obj in objects:
        try:
            result["sent"].append(request_extract(obj, author=author))
        except EgrnError as exc:
            result["skipped"].append(str(exc))
    return result


# --- разбор выписки -----------------------------------------------------------------------------

def _dec(value: str) -> str:
    try:
        return format(Decimal(value.replace(",", ".").replace(" ", "")).quantize(Decimal("0.01")), "f")
    except (InvalidOperation, AttributeError):
        return ""


def _party(el) -> tuple[str, str]:
    if el is None:
        return "", ""
    name = text(el, "name") or text(el, "full_name")
    if not name:
        parts = [text(el, n) for n in ("surname", "name", "patronymic")]
        name = " ".join(p for p in parts if p)
    return name, text(el, "inn")


def _in(el, parent: str, child: str) -> str:
    found = find(el, parent)
    return text(found, child) if found is not None else ""


def parse_extract(content) -> dict:
    kind = local(content).replace("extract_about_property_", "")
    data = {
        "kind": kind,
        "cad_number": text(content, "cad_number"),
        "number": text(content, "registration_number") or text(content, "extract_number"),
        "date": text(content, "date_formation"),
        "area": _dec(_in(content, "area", "value")),
        "address": text(content, "readable_address"),
        "purpose": _in(content, "permitted_use", "value") or text(content, "purpose"),
        "cadastral_value": _dec(_in(content, "cost", "value")),
        "cadastral_value_date": _in(content, "cost", "application_date"),
        "rights": [],
        "encumbrances": [],
    }
    for rec in findall(content, "right_record"):
        holder = find(rec, "right_holder")
        name, inn = _party(holder)
        data["rights"].append({
            "type": _in(rec, "right_type", "value"),
            "number": text(rec, "right_number"),
            "date": text(rec, "registration_date"),
            "holder": name,
            "inn": inn,
        })
    for rec in findall(content, "restrict_record"):
        party = find(rec, "restricted_rights_party")
        name, inn = _party(party)
        data["encumbrances"].append({
            "type": _in(rec, "restriction_encumbrance_type", "value"),
            "number": text(rec, "restriction_encumbrance_number"),
            "date": text(rec, "registration_date"),
            "start": text(rec, "start_date"),
            "end": text(rec, "end_date"),
            "party": name,
            "inn": inn,
        })
    if not data["cad_number"]:
        raise SmevError("В ответе Росреестра нет кадастрового номера")
    return data


# --- сравнение с карточкой --------------------------------------------------------------------

def _norm_address(value: str) -> str:
    value = (value or "").lower().replace("ё", "е")
    value = re.sub(r"\b(российская федерация|россия|краснодарский край)\b", " ", value)
    value = re.sub(r"\b(г|ул|д|пом|пр-кт|пер)\.?(?=\s|$)", " ", value)
    value = re.sub(r"\b(город|улица|дом|помещение|проспект|переулок)\b", " ", value)
    value = re.sub(r"\b\d{6}\b", " ", value)
    return " ".join(re.sub(r"[^\w]+", " ", value).split())


def _money(value) -> str:
    return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",") if value not in (None, "") else "—"


def _ru_date(value: str) -> str:
    try:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return value or ""


def compare(obj: PropertyObject, data: dict) -> list[dict]:
    rows = []
    if data.get("cad_number") and data["cad_number"] != obj.cadastral_number.strip():
        rows.append({"code": "cad_number", "label": "Кадастровый номер", "card": obj.cadastral_number,
                     "egrn": data["cad_number"], "applicable": False})
    if data.get("area"):
        card = format(obj.area.quantize(Decimal("0.01")), "f") if obj.area is not None else ""
        if card != data["area"]:
            rows.append({"code": "area", "label": LABELS["area"], "card": card or "—", "egrn": data["area"],
                         "applicable": True})
    if data.get("address") and _norm_address(data["address"]) != _norm_address(obj.address):
        rows.append({"code": "address", "label": LABELS["address"], "card": obj.address or "—", "egrn": data["address"],
                     "applicable": True})
    if data.get("purpose") and data["purpose"].strip().lower() != (obj.purpose or "").strip().lower():
        rows.append({"code": "purpose", "label": LABELS["purpose"], "card": obj.purpose or "—", "egrn": data["purpose"],
                     "applicable": True})
    if data.get("cadastral_value"):
        last = obj.values.filter(kind=PropertyValue.Kind.CADASTRAL).order_by("-date", "-pk").first()
        if last is None or format(last.amount, "f") != data["cadastral_value"]:
            card = f"{_money(last.amount)} на {last.date:%d.%m.%Y}" if last else "—"
            egrn = _money(data["cadastral_value"])
            if data.get("cadastral_value_date"):
                egrn += f" на {_ru_date(data['cadastral_value_date'])}"
            rows.append({"code": "cadastral_value", "label": LABELS["cadastral_value"], "card": card, "egrn": egrn,
                         "applicable": True})
    rows.extend(_compare_rights(obj, data))
    rows.extend(_compare_encumbrances(obj, data))
    return rows


def _right_kind(egrn_type: str) -> str:
    return RIGHT_KINDS.get((egrn_type or "").strip().lower(), "")


def _compare_rights(obj, data) -> list[dict]:
    today = timezone.localdate()
    active = [r for r in obj.rights.select_related("holder") if r.active_on(today)]
    known = {r.egrn_number for r in active if r.egrn_number}
    rows = []
    for item in data.get("rights", []):
        if item["number"] in known:
            continue
        kind = _right_kind(item["type"])
        match = [r for r in active if r.kind == kind and not r.egrn_number]
        egrn = f"{item['type']} № {item['number']} от {_ru_date(item['date'])} — {item['holder']}"
        if len(match) == 1:
            rows.append({"code": "rights", "label": LABELS["rights"], "card": f"{match[0].get_kind_display()} — "
                         f"{match[0].holder}, без номера регистрации", "egrn": egrn, "applicable": True,
                         "right": match[0].pk, "number": item["number"], "reg_date": item["date"]})
        else:
            rows.append({"code": "rights", "label": LABELS["rights"], "card": "Нет в карточке" if not match else
                         "Несколько подходящих прав", "egrn": egrn, "applicable": False})
    egrn_numbers = {item["number"] for item in data.get("rights", [])}
    for r in active:
        if r.egrn_number and r.egrn_number not in egrn_numbers:
            rows.append({"code": "rights", "label": LABELS["rights"], "card": f"{r.get_kind_display()} № {r.egrn_number}",
                         "egrn": "Нет в выписке — проверьте прекращение права", "applicable": False})
    return rows


def _compare_encumbrances(obj, data) -> list[dict]:
    today = timezone.localdate()
    active = [e for e in obj.encumbrances.all() if e.active_on(today)]
    known = {e.egrn_number for e in active if e.egrn_number}
    rows = []
    for item in data.get("encumbrances", []):
        if item["number"] and item["number"] in known:
            continue
        period = f", с {_ru_date(item['start'])}" if item.get("start") else ""
        period += f" по {_ru_date(item['end'])}" if item.get("end") else ""
        rows.append({"code": "encumbrances", "label": LABELS["encumbrances"],
                     "card": "Не внесено или без номера регистрации",
                     "egrn": f"{item['type']} № {item['number']}{period} — {item['party'] or 'лицо не указано'}",
                     "applicable": False})
    return rows


def handle_reply(exchange: PropertyExchange, reply: Reply) -> None:
    if local(reply.content) == "error":
        exchange.status = PropertyExchange.Status.REJECTED
        exchange.error = text(reply.content, "message") or "Росреестр отказал в предоставлении сведений"
        return
    data = parse_extract(reply.content)
    exchange.result = data
    exchange.diff = compare(exchange.object, data) if exchange.object_id else []


# --- актуализация карточки ------------------------------------------------------------------

@transaction.atomic
def apply_extract(exchange: PropertyExchange, codes: list[str], *, user, effective: date | None = None) -> list[str]:
    exchange = PropertyExchange.objects.select_for_update().get(pk=exchange.pk)
    if exchange.service != SERVICE or exchange.status != PropertyExchange.Status.ANSWERED:
        raise EgrnError("Вносить можно только полученную и ещё не применённую выписку")
    obj = exchange.object
    if obj is None or obj.status != PropertyObject.Status.ACTIVE:
        raise EgrnError("Объект не найден или исключён из реестра")
    chosen = [i for i, row in enumerate(exchange.diff) if row.get("applicable") and str(i) in codes]
    if not chosen:
        raise EgrnError("Отметьте сведения, которые нужно внести в карточку")
    data = exchange.result
    effective = effective or timezone.localdate()
    extract_date = parse_date(data.get("date")) or timezone.localdate()
    basis = PropertyBasisDocument.objects.create(
        subsystem=exchange.subsystem, kind=PropertyBasisDocument.Kind.EGRN, number=data.get("number", "")[:128],
        date=extract_date, issuer="Росреестр", title=f"Выписка из ЕГРН об объекте {data['cad_number']}",
        document=store_response(exchange, user, f"Выписка ЕГРН {data['cad_number']} от {extract_date:%d.%m.%Y}"),
    )
    applied, fields = [], {}
    for i in chosen:
        row = exchange.diff[i]
        code = row["code"]
        if code == "area":
            fields["area"] = Decimal(data["area"])
        elif code in ("address", "purpose"):
            fields[code] = data[code]
        elif code == "cadastral_value":
            PropertyValue.objects.create(object=obj, kind=PropertyValue.Kind.CADASTRAL, amount=Decimal(data["cadastral_value"]),
                                         date=parse_date(data.get("cadastral_value_date")) or extract_date, basis=basis)
        elif code == "rights":
            PropertyRight.objects.filter(pk=row["right"], object=obj).update(
                egrn_number=row["number"][:64], egrn_date=parse_date(row.get("reg_date")))
        applied.append(row["label"])
    if fields:
        try:
            change_object(obj, fields=fields, attrs={}, effective=effective, basis=basis, author=user,
                          note="Актуализация по выписке из ЕГРН")
        except property_history.HistoryError as exc:
            raise EgrnError(str(exc)) from exc
    exchange.status = PropertyExchange.Status.APPLIED
    exchange.basis = basis
    exchange.applied_by = user
    exchange.applied_at = timezone.now()
    exchange.result = {**data, "applied": applied, "effective": effective.isoformat()}
    exchange.save()
    return applied

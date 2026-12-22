"""ФНС: выписка из ЕГРЮЛ / ЕГРИП по ИНН, сравнение с карточкой субъекта, актуализация реквизитов.

Разбор — по структуре выписки ФНС (СвЮЛ / СвИП с атрибутами ОГРН, ИНН, КПП,
СвНаимЮЛ, СвАдресЮЛ, СвПрекрЮЛ). Прежние реквизиты уходят в историю субъекта.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from lxml import etree

from delayu.models_property import PropertySubject
from delayu.models_property_integrations import PropertyExchange
from delayu.services.property_objects import save_subject
from delayu.services.property_smev import (
    Reply,
    SmevError,
    find,
    local,
    parse_date,
    send_and_poll,
    store_response,
    text,
)

REQUEST_NS = "urn://delayu/property/egrul-request/1.0"
SERVICE = PropertyExchange.Service.EGRUL
FIELDS = {
    "name": "Полное наименование / ФИО",
    "short_name": "Краткое наименование",
    "kpp": "КПП",
    "ogrn": "ОГРН / ОГРНИП",
    "legal_address": "Адрес (место нахождения)",
    "is_active": "Статус в реестре ФНС",
}


class EgrulError(ValueError):
    pass


def inn_checksum_ok(inn: str) -> bool:
    if not inn.isdigit() or len(inn) not in (10, 12):
        return False
    digits = [int(c) for c in inn]

    def check(weights):
        return sum(w * d for w, d in zip(weights, digits, strict=False)) % 11 % 10

    if len(inn) == 10:
        return check((2, 4, 10, 3, 5, 9, 4, 6, 8)) == digits[9]
    return (check((7, 2, 4, 10, 3, 5, 9, 4, 6, 8)) == digits[10]
            and check((3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)) == digits[11])


def build_request(inn: str) -> etree._Element:
    root = etree.Element(f"{{{REQUEST_NS}}}EgrRequest", nsmap={"req": REQUEST_NS})
    etree.SubElement(root, f"{{{REQUEST_NS}}}register").text = "EGRUL" if len(inn) == 10 else "EGRIP"
    etree.SubElement(root, f"{{{REQUEST_NS}}}inn").text = inn
    return root


def request(subject: PropertySubject, *, author=None) -> PropertyExchange:
    inn = (subject.inn or "").strip()
    if subject.kind == PropertySubject.Kind.PERSON:
        raise EgrulError("Для физического лица выписка ЕГРЮЛ / ЕГРИП не запрашивается")
    if not inn.isdigit() or len(inn) not in (10, 12):
        raise EgrulError("ИНН должен состоять из 10 (организация) или 12 (предприниматель) цифр")
    return send_and_poll(subject.subsystem, SERVICE, build_request(inn), key=inn, author=author, subject=subject)


# --- разбор -------------------------------------------------------------------------------------

def _attr(el, name: str) -> str:
    return (el.get(name) or "").strip() if el is not None else ""


def _address(content) -> str:
    adr = find(content, "АдресРФ")
    if adr is None:
        return text(content, "АдрРФЕГРЮЛ") or _attr(find(content, "СвАдресЮЛ"), "Адрес")
    parts = []
    if _attr(adr, "Индекс"):
        parts.append(_attr(adr, "Индекс"))
    region = find(adr, "Регион")
    if region is not None and _attr(region, "НаимРегион"):
        parts.append(f"{_attr(region, 'НаимРегион').title()} {_attr(region, 'ТипРегион').lower()}".strip())
    for tag, type_attr, name_attr in (("Город", "ТипГород", "НаимГород"), ("Улица", "ТипУлица", "НаимУлица")):
        el = find(adr, tag)
        if el is not None and _attr(el, name_attr):
            parts.append(f"{_attr(el, type_attr).lower()} {_attr(el, name_attr).title()}".strip())
    if _attr(adr, "Дом"):
        parts.append(_attr(adr, "Дом"))
    if _attr(adr, "Кварт"):
        parts.append(_attr(adr, "Кварт"))
    return ", ".join(parts)


def parse(content) -> dict:
    ul = find(content, "СвЮЛ")
    if ul is not None:
        names = find(ul, "СвНаимЮЛ")
        short = find(names, "СвНаимЮЛСокр") if names is not None else None
        head = find(ul, "СведДолжнФЛ")
        fio = find(head, "СвФЛ") if head is not None else None
        stop = find(ul, "СвПрекрЮЛ")
        return {
            "register": "ЕГРЮЛ",
            "date": _attr(ul, "ДатаВып"),
            "inn": _attr(ul, "ИНН"),
            "kpp": _attr(ul, "КПП"),
            "ogrn": _attr(ul, "ОГРН"),
            "opf": _attr(ul, "ПолнНаимОПФ"),
            "name": _attr(names, "НаимЮЛПолн"),
            "short_name": _attr(short, "НаимСокр"),
            "address": _address(ul),
            "head": " ".join(p for p in (_attr(fio, "Фамилия"), _attr(fio, "Имя"), _attr(fio, "Отчество")) if p),
            "head_position": _attr(find(head, "СвДолжн") if head is not None else None, "НаимДолжн"),
            "terminated": _attr(stop, "ДатаПрекрЮЛ"),
        }
    ip = find(content, "СвИП")
    if ip is None:
        raise SmevError("В ответе ФНС нет сведений о юридическом лице или предпринимателе")
    fio = find(ip, "ФИОРус")
    stop = find(ip, "СвПрекрФЛ")
    if stop is None:
        stop = find(ip, "СвПрекр")
    name = " ".join(p for p in (_attr(fio, "Фамилия"), _attr(fio, "Имя"), _attr(fio, "Отчество")) if p)
    return {
        "register": "ЕГРИП",
        "date": _attr(ip, "ДатаВып"),
        "inn": _attr(ip, "ИННФЛ"),
        "kpp": "",
        "ogrn": _attr(ip, "ОГРНИП"),
        "opf": "Индивидуальный предприниматель",
        "name": f"Индивидуальный предприниматель {name}" if name else "",
        "short_name": f"ИП {name}" if name else "",
        "address": "",
        "head": name,
        "head_position": "",
        "terminated": _attr(stop, "ДатаПрекрФЛ") or _attr(stop, "ДатаПрекр"),
    }


def _same(a: str, b: str) -> bool:
    return " ".join((a or "").lower().replace("ё", "е").split()) == " ".join((b or "").lower().replace("ё", "е").split())


def compare(subject: PropertySubject, data: dict) -> list[dict]:
    rows = []
    for field in ("name", "short_name", "kpp", "ogrn"):
        value = data.get(field) or ""
        if value and not _same(value, getattr(subject, field)):
            rows.append({"code": field, "label": FIELDS[field], "card": getattr(subject, field) or "—", "egrn": value,
                         "applicable": True})
    if data.get("address") and not _same(data["address"], subject.legal_address):
        rows.append({"code": "legal_address", "label": FIELDS["legal_address"], "card": subject.legal_address or "—",
                     "egrn": data["address"], "applicable": True})
    if data.get("terminated") and subject.is_active:
        rows.append({"code": "is_active", "label": FIELDS["is_active"], "card": "Действует",
                     "egrn": f"Деятельность прекращена {parse_date(data['terminated']):%d.%m.%Y}"
                     if parse_date(data["terminated"]) else "Деятельность прекращена", "applicable": True})
    return rows


def handle_reply(exchange: PropertyExchange, reply: Reply) -> None:
    if local(reply.content) == "error":
        exchange.status = PropertyExchange.Status.REJECTED
        exchange.error = text(reply.content, "message") or "ФНС не предоставила сведения"
        return
    data = parse(reply.content)
    if data["inn"] and data["inn"] != exchange.key:
        raise SmevError(f"ИНН в ответе ({data['inn']}) не совпадает с запрошенным ({exchange.key})")
    if not inn_checksum_ok(exchange.key):
        data["warning"] = "Контрольные цифры ИНН в карточке не сходятся — проверьте ИНН"
    exchange.result = data
    exchange.diff = compare(exchange.subject, data) if exchange.subject_id else []


@transaction.atomic
def apply(exchange: PropertyExchange, rows: list[str], *, user) -> list[str]:
    exchange = PropertyExchange.objects.select_for_update().get(pk=exchange.pk)
    if exchange.service != SERVICE or exchange.status != PropertyExchange.Status.ANSWERED:
        raise EgrulError("Вносить можно только полученную и ещё не применённую выписку")
    subject = exchange.subject
    if subject is None:
        raise EgrulError("Субъект удалён")
    chosen = [exchange.diff[i] for i in range(len(exchange.diff))
              if exchange.diff[i].get("applicable") and str(i) in rows]
    if not chosen:
        raise EgrulError("Отметьте сведения, которые нужно внести в карточку")
    data = exchange.result
    for row in chosen:
        if row["code"] == "is_active":
            subject.is_active = False
        elif row["code"] == "legal_address":
            subject.legal_address = data["address"][:512]
        else:
            setattr(subject, row["code"], data[row["code"]][:subject._meta.get_field(row["code"]).max_length])
    extract_date = parse_date(data.get("date")) or timezone.localdate()
    doc = store_response(exchange, user, f"Выписка {data['register']} ИНН {exchange.key} от {extract_date:%d.%m.%Y}")
    save_subject(subject, effective=extract_date, author=user,
                 note=f"Выписка из {data['register']} от {extract_date:%d.%m.%Y}")
    exchange.status = PropertyExchange.Status.APPLIED
    exchange.applied_by = user
    exchange.applied_at = timezone.now()
    exchange.result = {**data, "applied": [row["label"] for row in chosen], "document": doc.pk}
    exchange.save()
    return exchange.result["applied"]

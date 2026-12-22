"""Код ФИАС и площадь дома по нажатию кнопки на карточке.

ФИАС берётся из подсказки адреса DaData, только если улица и номер дома совпали.
Площадь запрашивается в НСПД Росреестра по кадастровому номеру этого дома.
Пустая площадь карточки заполняется ответом. Уже записанная площадь не заменяется.
"""
from __future__ import annotations

import os
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx

_READY = False
_FIAS = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)
_CAD = re.compile(r"^\d{2}:\d{2}:\d+:\d+$")
_SQM = re.compile(r"^\d{1,7}(\.\d{1,2})?$")
_AREA_KEYS = ("build_record_area", "specified_area", "area", "params_area")
_NSPD = "https://nspd.gov.ru/api/geoportal/v2/search/geoportal?thematicSearchId=1&query={}"
_MAX_AREA = Decimal("500000")


def ensure_fias_column() -> None:
    global _READY
    if _READY:
        return
    from django.db import connection
    from django.db.utils import OperationalError, ProgrammingError

    from delayu.models_uzhv import MunicipalBuilding

    table = MunicipalBuilding._meta.db_table
    try:
        with connection.cursor() as cursor:
            present = {
                column.name
                for column in connection.introspection.get_table_description(cursor, table)
            }
            if "fias_id" not in present:
                cursor.execute(
                    f'ALTER TABLE "{table}" ADD COLUMN fias_id varchar(36) NOT NULL DEFAULT \'\''
                )
            if "fias_facts" not in present:
                cursor.execute(
                    f'ALTER TABLE "{table}" ADD COLUMN fias_facts jsonb NOT NULL DEFAULT \'{{}}\'::jsonb'
                )
            if "rosreestr_facts" not in present:
                cursor.execute(
                    f'ALTER TABLE "{table}" ADD COLUMN rosreestr_facts jsonb NOT NULL DEFAULT \'{{}}\'::jsonb'
                )
    except (ProgrammingError, OperationalError):
        return
    _READY = True


def registry_notice(params) -> str:
    fias = params.get("fias") or ""
    area = params.get("area") or ""
    if fias == "saved":
        return "Сведения ФИАС записаны на карточку."
    if fias == "miss":
        return "По этому адресу код ФИАС не найден."
    if fias == "off":
        return "Сервис адресов не настроен, код ФИАС запросить нечем."
    if fias == "bad":
        return "Сервис адресов не ответил. Повторите запрос."
    sqm = params.get("sqm") or ""
    sqm_ok = bool(_SQM.fullmatch(sqm))
    if area == "saved":
        return "Площадь из Росреестра записана в карточку."
    if area == "kept" and sqm_ok:
        return f"По Росреестру {sqm} м². В карточке площадь уже была, она не заменена."
    if area == "same":
        return "Площадь по Росреестру совпадает с карточкой."
    if area == "miss":
        return "Росреестр не вернул площадь по этому дому."
    if area == "nocad":
        return "У дома нет кадастрового номера, площадь в Росреестре запросить не по чему."
    if area == "down":
        return "Росреестр с этого сервера не открывается. Площадь не получена."
    return ""


_FIAS_LABELS = (
    ("Адрес ГАР", "value"),
    ("Код дома", "house_fias_id"),
    ("Код улицы", "street_fias_id"),
    ("Индекс", "postal_code"),
    ("Регион", "region_with_type"),
    ("Город", "city_with_type"),
    ("Улица", "street_with_type"),
    ("Дом", "house"),
    ("Корпус", "block"),
    ("Кадастровый номер дома", "house_cadnum"),
    ("ОКАТО", "okato"),
    ("ОКТМО", "oktmo"),
    ("Налоговая", "tax_office"),
    ("Широта", "geo_lat"),
    ("Долгота", "geo_lon"),
)


def fias_rows(facts) -> list[dict]:
    rows = []
    data = facts or {}
    for label, key in _FIAS_LABELS:
        value = str(data.get(key) or data.get(label) or "").strip()
        if value:
            rows.append({"label": label, "value": value})
    return rows


def rosreestr_rows(facts) -> list[dict]:
    rows = []
    for label, value in (facts or {}).items():
        text = str(value or "").strip()
        if text:
            rows.append({"label": label, "value": text})
    return rows


def _fias_facts_from_info(info: dict, suggestion_value: str = "") -> dict:
    facts = {}
    if suggestion_value:
        facts["value"] = suggestion_value
    for _label, key in _FIAS_LABELS:
        if key == "value":
            continue
        value = info.get(key)
        if value not in (None, ""):
            facts[key] = str(value).strip()
    return facts


def apply_fias(building) -> str:
    ensure_fias_column()
    code, rows = _address_hints(building.address)
    if code:
        return code
    for parsed, info in rows:
        fias = str(info.get("house_fias_id") or "").strip().lower()
        if _FIAS.fullmatch(fias) and _house_matches(parsed, info):
            building.fias_id = fias
            building.fias_facts = _fias_facts_from_info(info)
            building.save(update_fields=["fias_id", "fias_facts"])
            return "saved"
    return "miss"


def apply_rosreestr_area(building) -> tuple[str, str]:
    ensure_fias_column()
    cadastral = _cadastral(building.cadastral_number)
    discovered = ""
    if not cadastral:
        discovered = _cadastral_for_address(building.address)
        cadastral = discovered
    if not cadastral:
        return "nocad", ""
    facts = _facts_from_nspd(cadastral)
    area = _area_from_facts(facts)
    if facts:
        building.rosreestr_facts = facts
        building.save(update_fields=["rosreestr_facts"])
    if area is None:
        return "down" if _last_nspd_down else "miss", ""
    text = format(area, "f")
    fields = []
    if discovered and not (building.cadastral_number or "").strip():
        building.cadastral_number = discovered
        fields.append("cadastral_number")
    current = building.total_area_sqm
    if current is None:
        building.total_area_sqm = area
        fields.append("total_area_sqm")
        if fields:
            building.save(update_fields=fields)
        return "saved", ""
    if fields:
        building.save(update_fields=fields)
    if Decimal(current).quantize(Decimal("0.01")) == area:
        return "same", ""
    return "kept", text


_last_nspd_down = False


def _address_hints(address: str) -> tuple[str, list]:
    """Подсказки дома в Краснодаре. Сырой адрес фонда DaData часто не узнаёт."""
    from delayu.services.dadata import is_configured, suggest
    from delayu.services.uzhv_address import TYPE_LABEL, parse_house_address

    parsed = parse_house_address(address)
    if not parsed.name or not parsed.house:
        return "miss", []
    if not is_configured():
        return "off", []
    street = " ".join(
        part
        for part in (TYPE_LABEL.get(parsed.type_code, ""), parsed.ordinal, parsed.name)
        if part
    )
    house = f"д. {parsed.house}"
    if parsed.corpus:
        house += f" корп. {parsed.corpus}"
    query = f"Краснодар, {street}, {house}"
    attempts = (
        {
            "locations": [{"city": "Краснодар"}],
            "from_bound": {"value": "house"},
            "to_bound": {"value": "house"},
        },
        {"locations": [{"region": "Краснодарский"}]},
    )
    failed = False
    for extra in attempts:
        try:
            data = suggest("address", query, count=5, extra=extra)
        except Exception:
            return "bad", []
        if data.get("configured") is False:
            return "off", []
        if data.get("error"):
            failed = True
            continue
        items = data.get("suggestions") or []
        if items:
            return "", [
                (parsed, {**(item.get("data") or {}), "value": item.get("value") or ""})
                for item in items
            ]
    return "bad" if failed else "miss", []


def _fias_for_address(address: str) -> str:
    code, rows = _address_hints(address)
    if code:
        return f"err:{code}"
    for parsed, info in rows:
        fias = str(info.get("house_fias_id") or "").strip().lower()
        if _FIAS.fullmatch(fias) and _house_matches(parsed, info):
            return fias
    return "err:miss"


def _cadastral_for_address(address: str) -> str:
    code, rows = _address_hints(address)
    if code:
        return ""
    for parsed, info in rows:
        cadastral = _cadastral(info.get("house_cadnum") or "")
        if cadastral and _house_matches(parsed, info):
            return cadastral
    return ""


def _house_matches(parsed, info: dict) -> bool:
    theirs = _norm(info.get("house"))
    ours = _norm(parsed.house)
    if not theirs or not ours:
        return False
    if theirs != ours:
        liter = _norm(parsed.liter)
        if not liter or not theirs.startswith(ours) or liter not in theirs:
            return False
    corpus = _norm(parsed.corpus)
    block = _norm(info.get("block"))
    if corpus and block and corpus != block:
        return False
    street = _norm(info.get("street") or info.get("settlement"))
    name = _norm(parsed.name)
    return bool(name and street and (name in street or street in name))


def _norm(value) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", str(value or "").lower().replace("ё", "е"))


def _cadastral(value) -> str:
    text = re.sub(r"\s+", "", str(value or ""))
    return text if _CAD.fullmatch(text) else ""


_NSPD_LABELS = (
    ("Кадастровый номер", ("cad_num", "cad_number", "cadastral_number", "cadNum")),
    ("Адрес", ("readable_address", "address", "note")),
    ("Площадь, м²", ("build_record_area", "specified_area", "area", "params_area")),
    ("Назначение", ("purpose", "building_purpose", "permitted_use_name")),
    ("Статус", ("status", "state", "common_data_status")),
    ("Кадастровая стоимость", ("cost_value", "cad_cost", "cadastral_cost")),
    ("Этажность", ("floors", "floors_count")),
    ("Год постройки", ("year_built", "build_year")),
    ("Год ввода", ("year_commisioning", "commissioning_year")),
    ("Форма собственности", ("ownership_type", "right_type")),
    ("Наименование", ("name", "object_name")),
)


def _facts_from_nspd(cadastral: str) -> dict:
    global _last_nspd_down
    _last_nspd_down = False
    template = os.getenv("PROPERTY_NSPD_URL", "").strip() or _NSPD
    url = template.format(quote(cadastral, safe=""))
    try:
        response = httpx.get(
            url,
            timeout=12.0,
            follow_redirects=True,
            headers={"Accept": "application/json"},
        )
    except httpx.HTTPError:
        _last_nspd_down = True
        return {}
    if response.status_code != 200:
        _last_nspd_down = True
        return {}
    try:
        payload = response.json()
    except ValueError:
        _last_nspd_down = True
        return {}
    from delayu.services.property_nspd import _features

    for feature in _features(payload):
        if _feature_cadastral(feature) != cadastral:
            continue
        return _facts_of(feature)
    return {}


def _facts_of(feature: dict) -> dict:
    props = feature.get("properties") or {}
    options = props.get("options") if isinstance(props.get("options"), dict) else {}
    facts = {}
    for label, keys in _NSPD_LABELS:
        for source in (options, props):
            value = ""
            for key in keys:
                raw = source.get(key)
                if raw not in (None, ""):
                    value = str(raw).strip()
                    break
            if value:
                facts[label] = value
                break
    return facts


def _area_from_facts(facts: dict) -> Decimal | None:
    raw = (facts or {}).get("Площадь, м²")
    if raw in (None, ""):
        return None
    try:
        value = Decimal(str(raw).replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if Decimal("0") < value <= _MAX_AREA:
        return value
    return None


def _area_from_nspd(cadastral: str) -> Decimal | None:
    return _area_from_facts(_facts_from_nspd(cadastral))


def _feature_cadastral(feature: dict) -> str:
    props = feature.get("properties") or {}
    options = props.get("options") if isinstance(props.get("options"), dict) else {}
    for source in (options, props):
        for key in ("cad_num", "cad_number", "cadastral_number", "cadNum"):
            cadastral = _cadastral(source.get(key))
            if cadastral:
                return cadastral
    return ""


def _area_of(feature: dict) -> Decimal | None:
    props = feature.get("properties") or {}
    options = props.get("options") if isinstance(props.get("options"), dict) else {}
    for key in _AREA_KEYS:
        raw = options.get(key)
        if raw in (None, ""):
            continue
        try:
            value = Decimal(str(raw).replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            continue
        if Decimal("0") < value <= _MAX_AREA:
            return value
    return None

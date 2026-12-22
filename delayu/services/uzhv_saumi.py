"""Обмен жилфонда УЖВ с САУМИ.

Читаются только SM.OBJECTS, SM.BUILDINGS и SM.PROPERTY. Остальные таблицы
схемы SM в обмен не входят. Учебный контур имущества не используется.
Пароль берётся из окружения и в код не записывается.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal

from delayu.services.uzhv_address import parse_house_address

SCHEMA = "SM"
TABLES = ("OBJECTS", "BUILDINGS", "PROPERTY")
READER = "UZHV_READ"
DEFAULT_HOST = "10.240.240.6"
DEFAULT_PORT = 1521
DEFAULT_SERVICE = "mmpsrv"
ORACLE_CLIENT = r"C:\laragon\oracle\instantclient_19_21"

_PULLING: ContextVar[bool] = ContextVar("uzhv_saumi_pull", default=False)
_READY = False
_IDENT = re.compile(r"^[A-Z][A-Z0-9_$#]{0,29}$")

KEY_COLUMNS = (
    "OBJ_ID",
    "OBJECT_ID",
    "BUILDING_ID",
    "BLD_ID",
    "ID",
    "N_OBJECT",
    "OBJECTID",
)
ADDRESS_COLUMNS = (
    "ADDRESS",
    "ADDR",
    "FULL_ADDRESS",
    "ADDRESS_FULL",
    "OBJECT_ADDRESS",
    "BUILDING_ADDRESS",
    "ADDR_STR",
    "ADR",
)
OBJECT_COLUMNS = ("OBJECTS_ID", "OBJ_ID", "OBJECT_ID", "ID_OBJECT", "OBJECTID", "N_OBJECT")
TYPE_COLUMNS = (
    "OBJ_TYPE",
    "OBJECT_TYPE",
    "TYPE_NAME",
    "VID",
    "KIND",
    "NAZN",
    "PURPOSE",
    "FUND",
)
BUILDING_FIELDS = (
    "address",
    "cadastral_number",
    "floors",
    "year_built",
    "condition",
    "total_area_sqm",
    "residents_count",
)
PREMISE_FIELDS = ("number", "area_sqm", "rooms", "status")
# Снимок полей OBJECTS и BUILDINGS. В карточку дома не записывается.
# Столбцы *_ID — ссылки на справочники, их в снимок не кладём.
SNAPSHOT_CATALOG = (
    ("o", "DESCRIPTION", "Описание"),
    ("o", "INVNO", "Инвентарный номер"),
    ("o", "REGNO", "Реестровый номер"),
    ("o", "REGNO_DATE", "Дата реестрового номера"),
    ("o", "KADASTRNO", "Кадастровый номер объекта"),
    ("o", "KADASTRNO_OLD", "Прежний кадастровый номер"),
    ("o", "GROUND_NO", "Номер земельного участка"),
    ("o", "WEARCODE", "Износ"),
    ("o", "WEARNORM", "Норма износа"),
    ("o", "OKOF", "ОКОФ"),
    ("o", "OKOF_NEW", "ОКОФ, новый"),
    ("o", "IS_MONUMENT", "Памятник"),
    ("o", "MN_NAME", "Наименование памятника"),
    ("o", "MN_MEMO", "Сведения о памятнике"),
    ("o", "BTI_DATE", "Дата БТИ"),
    ("o", "USING_TYPE", "Вид использования"),
    ("o", "COMMENT2", "Примечание САУМИ"),
    ("o", "EXISTS_SINCE", "Объект существует с"),
    ("o", "EXISTS_END", "Объект существует по"),
    ("o", "ISREALESTATE", "Недвижимость"),
    ("o", "CHANGE_DATE", "Дата изменения объекта"),
    ("o", "CHANGE_DOC", "Документ изменения объекта"),
    ("b", "BUILDYEAR", "Год постройки"),
    ("b", "ENTERYEAR", "Год ввода"),
    ("b", "ENTER_DATE", "Дата ввода"),
    ("b", "SQUARE", "Общая площадь, м²"),
    ("b", "LIVING_SQUARE", "Жилая площадь, м²"),
    ("b", "USEFUL_SQUARE", "Полезная площадь, м²"),
    ("b", "HELP_SQUARE", "Вспомогательная площадь, м²"),
    ("b", "FLOORCOUNT", "Этажность"),
    ("b", "FLOORCOUNT_IN", "Подземных этажей"),
    ("b", "APART_COUNT", "Квартир по САУМИ"),
    ("b", "KADASTRNO", "Кадастровый номер здания"),
    ("b", "KADASTRNO_BASE", "Кадастровый номер основания"),
    ("b", "KADNO_DATE", "Дата кадастрового номера"),
    ("b", "LEVELNAME", "Уровень"),
    ("b", "INFO", "Сведения о здании"),
    ("b", "PLACES_GENERAL", "Количество мест"),
    ("b", "ON_FACADE", "На фасаде"),
    ("b", "BASEBUILDING", "Основное строение"),
    ("b", "ISREALESTATE", "Здание — недвижимость"),
    ("b", "EXISTS_SINCE", "Здание существует с"),
    ("b", "EXISTS_END", "Здание существует по"),
    ("b", "CHANGE_DATE", "Дата изменения здания"),
    ("b", "CHANGE_DOC", "Документ изменения здания"),
    ("b", "BL_ELECTRIC", "Электричество"),
    ("b", "BL_WATER", "Водоснабжение"),
    ("b", "BL_HOT", "Горячая вода"),
    ("b", "BL_HWATER", "Хозяйственный водопровод"),
    ("b", "BL_DRAIN", "Канализация"),
    ("b", "BL_GAZ", "Газ"),
    ("b", "BL_VENT", "Вентиляция"),
    ("b", "BL_LIFT", "Лифт"),
    ("b", "BL_GARBAGEBIN", "Мусоропровод"),
    ("b", "BL_PHONE", "Телефон"),
    ("b", "BL_TV", "Телевидение"),
)
_LIVING = ("жил", "мкд", "кварти", "здан", "дом", "помещ", "house")
_NOT_LIVING = ("земел", "участ", "транспорт", "автомоб", "движим", "акци", "сооруж")


class SaumiError(RuntimeError):
    pass


def redact(text: str, *secrets: str) -> str:
    cleaned = str(text)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def pulling():
    """Пока идёт забор, правки из САУМИ не ставятся в очередь на возврат."""
    return _pull_scope()


@contextmanager
def _pull_scope():
    token = _PULLING.set(True)
    try:
        yield
    finally:
        _PULLING.reset(token)


def is_pulling() -> bool:
    return _PULLING.get()


def quote_ident(name: str) -> str:
    ident = str(name or "").upper()
    if not _IDENT.match(ident):
        raise SaumiError(f"Недопустимое имя объекта Oracle: {ident[:40]}")
    return ident


def password_literal(password: str) -> str:
    if not password or any(char in password for char in '"\x00\r\n'):
        raise SaumiError("Пароль чтения пустой или содержит кавычку")
    if len(password.encode("utf-8")) > 30:
        raise SaumiError("Oracle 11.2 принимает пароль не длиннее 30 байт")
    return '"' + password + '"'


def normalize_saumi_address(value: str) -> str:
    """Убирает край и город, чтобы адрес САУМИ сравнивался с адресом жилфонда."""
    text = " ".join(str(value or "").replace("ё", "е").replace("Ё", "Е").split())
    text = re.sub(r"^краснодарский край\s*,?\s*", "", text, flags=re.I)
    text = re.sub(r"^г\.?\s*краснодар\s*,?\s*", "", text, flags=re.I)
    text = re.sub(r"(внутригородск\w+|внуригородск\w+)\s+округ", "округ", text, flags=re.I)
    return text


def pick_address(columns: list[str]) -> str:
    names = {column.upper() for column in columns}
    for name in ("OFFICIAL_ADDR", "FULL_ADDRESS", "ADDRESS", "ADDR_STR", "ADDR"):
        if name in names:
            return name
    for column in columns:
        upper = column.upper()
        if upper.endswith("_ID"):
            continue
        if "ADDRESS" in upper or upper.endswith("ADDR"):
            return upper
    return ""


def pick_column(columns: list[str], preferred: tuple[str, ...], contains: tuple[str, ...] = ()) -> str:
    by_name = {column.upper(): column.upper() for column in columns}
    for name in preferred:
        if name in by_name:
            return by_name[name]
    for column in columns:
        upper = column.upper()
        if any(part in upper for part in contains):
            return upper
    return ""


def is_residential(value: str) -> bool | None:
    text = str(value or "").lower().replace("ё", "е")
    if not text:
        return None
    living = any(part in text for part in _LIVING)
    other = any(part in text for part in _NOT_LIVING)
    if living and not other:
        return True
    if other and not living:
        return False
    return None


def field_changes(before: dict | None, after: dict, names: tuple[str, ...]) -> list[tuple[str, str, str]]:
    if not before:
        return []
    changes = []
    for name in names:
        old = _flat(before.get(name))
        new = _flat(after.get(name))
        if old != new:
            changes.append((name, old[:500], new[:500]))
    return changes


def _flat(value) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def present_value(value) -> str:
    """Текст для блока САУМИ. Пустое значение на карточку не попадает."""
    if hasattr(value, "read"):
        try:
            value = value.read()
        except Exception:
            return ""
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.hour == value.minute == value.second == 0:
            return value.strftime("%d.%m.%Y")
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, float):
        text = format(value, "f")
    else:
        text = str(value).strip()
        if text in {"Y", "y"}:
            return "Да"
        if text in {"N", "n"}:
            return "Нет"
        return text[:500]
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


SAUMI_HEADLINE = (
    ("floors", ("Этажность",)),
    ("year", ("Год постройки", "Год ввода")),
    ("area", ("Общая площадь, м²",)),
    ("apartments", ("Квартир по САУМИ",)),
)
SAUMI_GROUPS = (
    (
        "Площади",
        "ri-ruler-2-line",
        "tiles",
        ("Жилая площадь, м²", "Полезная площадь, м²", "Вспомогательная площадь, м²"),
    ),
    (
        "Дом",
        "ri-building-2-line",
        "tiles",
        ("Подземных этажей", "Год ввода", "Дата ввода", "Уровень", "Количество мест", "Основное строение"),
    ),
    (
        "Учёт",
        "ri-file-list-3-line",
        "tiles",
        (
            "Кадастровый номер здания",
            "Кадастровый номер объекта",
            "Кадастровый номер основания",
            "Прежний кадастровый номер",
            "Дата кадастрового номера",
            "Инвентарный номер",
            "Реестровый номер",
            "Дата реестрового номера",
            "Номер земельного участка",
            "Износ",
            "Норма износа",
            "ОКОФ",
            "ОКОФ, новый",
            "Вид использования",
            "Недвижимость",
            "Здание — недвижимость",
        ),
    ),
    (
        "Коммуникации",
        "ri-flashlight-line",
        "chips",
        (
            "Электричество",
            "Водоснабжение",
            "Горячая вода",
            "Хозяйственный водопровод",
            "Канализация",
            "Газ",
            "Вентиляция",
            "Лифт",
            "Мусоропровод",
            "Телефон",
            "Телевидение",
            "На фасаде",
        ),
    ),
    (
        "Сведения",
        "ri-sticky-note-line",
        "notes",
        (
            "Описание",
            "Сведения о здании",
            "Примечание САУМИ",
            "Памятник",
            "Наименование памятника",
            "Сведения о памятнике",
            "Дата БТИ",
            "Объект существует с",
            "Объект существует по",
            "Здание существует с",
            "Здание существует по",
            "Дата изменения объекта",
            "Документ изменения объекта",
            "Дата изменения здания",
            "Документ изменения здания",
        ),
    ),
)


_UTILITY_LABELS = (
    ("Электричество", "Электричество"),
    ("Водоснабжение", "Вода"),
    ("Горячая вода", "Горячая вода"),
    ("Хозяйственный водопровод", "Водопровод"),
    ("Канализация", "Канализация"),
    ("Газ", "Газ"),
    ("Вентиляция", "Вентиляция"),
    ("Лифт", "Лифт"),
    ("Мусоропровод", "Мусоропровод"),
    ("Телефон", "Телефон"),
    ("Телевидение", "ТВ"),
    ("На фасаде", "Фасад"),
)
_NOISE = {"да", "нет"}


def _fact(facts: dict, name: str) -> str:
    return str(facts.get(name) or "").strip()


def _informative(value: str) -> bool:
    return bool(value) and value.casefold() not in _NOISE


def _line(label: str, value: str, *, wide: bool = False) -> dict:
    return {"label": label, "value": value, "wide": wide or len(value) > 42}


def _pair(facts: dict, left: str, right: str, label: str) -> dict | None:
    first = _fact(facts, left)
    second = _fact(facts, right)
    if first and second and first == second:
        return _line(label, first)
    return None


def saumi_presentation(link) -> dict | None:
    """Плотная вкладка САУМИ: без плашек на одно слово и без ответов «да/нет» в тексте."""
    if link is None:
        return None
    facts = dict(link.snapshot or {})
    used = set()
    headline = {}
    for key, names in SAUMI_HEADLINE:
        value = ""
        for name in names:
            if _fact(facts, name):
                value = _fact(facts, name)
                used.add(name)
                break
        headline[key] = value
    headline["year_label"] = "Год ввода" if _fact(facts, "Год ввода") and not _fact(facts, "Год постройки") else "Год постройки"

    def take(name: str) -> str:
        if name in used:
            return ""
        value = _fact(facts, name)
        if value:
            used.add(name)
        return value

    groups = []
    house = []
    level = take("Уровень")
    if _informative(level):
        house.append(_line("Уровень", level, wide=True))
    entry_year = _fact(facts, "Год ввода")
    entry_date = _fact(facts, "Дата ввода")
    used.update(("Год ввода", "Дата ввода"))
    if entry_year and entry_date == f"01.01.{entry_year}":
        entry_date = ""
    if entry_year and entry_year != headline["year"]:
        house.append(_line("Год ввода", entry_year))
    if _informative(entry_date):
        house.append(_line("Дата ввода", entry_date))
    for label, name in (
        ("Подземных этажей", "Подземных этажей"),
        ("Квартир", "Квартир по САУМИ"),
        ("Мест", "Количество мест"),
        ("Литера", "Литера"),
        ("Этаж", "Этаж"),
    ):
        value = take(name)
        if _informative(value):
            house.append(_line(label, value))
    if house:
        groups.append({"title": "Дом", "icon": "ri-building-2-line", "kind": "rows", "items": house})

    areas = []
    for label, name in (
        ("Жилая, м²", "Жилая площадь, м²"),
        ("Полезная, м²", "Полезная площадь, м²"),
        ("Вспомогательная, м²", "Вспомогательная площадь, м²"),
    ):
        value = take(name)
        if _informative(value):
            areas.append(_line(label, value))
    take("Общая площадь, м²")
    if areas:
        groups.append({"title": "Площади", "icon": "ri-ruler-2-line", "kind": "rows", "items": areas})

    registry = []
    shared_cadastral = _pair(facts, "Кадастровый номер здания", "Кадастровый номер объекта", "Кадастровый номер")
    if shared_cadastral:
        take("Кадастровый номер здания")
        take("Кадастровый номер объекта")
        registry.append(shared_cadastral)
    else:
        for label, name in (
            ("Кадастровый номер", "Кадастровый номер здания"),
            ("Кадастровый номер объекта", "Кадастровый номер объекта"),
        ):
            value = take(name)
            if _informative(value):
                registry.append(_line(label, value))
    for label, name in (
        ("Кадастр основания", "Кадастровый номер основания"),
        ("Прежний кадастр", "Прежний кадастровый номер"),
        ("Дата кадастра", "Дата кадастрового номера"),
        ("Инвентарный номер", "Инвентарный номер"),
        ("Реестровый номер", "Реестровый номер"),
        ("Дата реестра", "Дата реестрового номера"),
        ("ОКОФ", "ОКОФ"),
        ("ОКОФ, новый", "ОКОФ_NEW_PLACEHOLDER"),
        ("Участок", "Номер земельного участка"),
        ("Износ", "Износ"),
        ("Норма износа", "Норма износа"),
        ("Использование", "Вид использования"),
        ("Литера", "Литера"),
        ("Тип строения", "Тип строения"),
        ("Материал стен", "Материал стен"),
        ("Назначение", "Назначение"),
    ):
        if name == "ОКОФ_NEW_PLACEHOLDER":
            name = "ОКОФ, новый"
        value = take(name)
        if _informative(value):
            registry.append(_line(label, value))
    real_estate = take("Недвижимость")
    if real_estate:
        registry.append(_line("Недвижимость", real_estate))
    if registry:
        groups.append({"title": "Учёт", "icon": "ri-file-list-3-line", "kind": "rows", "items": registry})

    changes = []
    shared_date = _pair(facts, "Дата изменения здания", "Дата изменения объекта", "Дата изменения")
    shared_doc = _pair(facts, "Документ изменения здания", "Документ изменения объекта", "Документ")
    if shared_date:
        take("Дата изменения здания")
        take("Дата изменения объекта")
        changes.append(shared_date)
    if shared_doc:
        take("Документ изменения здания")
        take("Документ изменения объекта")
        changes.append(shared_doc)
    for label, name in (
        ("Дата изменения", "Дата изменения здания"),
        ("Документ", "Документ изменения здания"),
        ("Дата изменения объекта", "Дата изменения объекта"),
        ("Документ объекта", "Документ изменения объекта"),
        ("Существует с", "Здание существует с"),
        ("Существует по", "Здание существует по"),
        ("Объект с", "Объект существует с"),
        ("Объект по", "Объект существует по"),
        ("Дата БТИ", "Дата БТИ"),
        ("Дата начала", "Дата начала"),
        ("Дата окончания", "Дата окончания"),
        ("Дата изменения", "Дата изменения"),
        ("Документ изменения", "Документ изменения"),
    ):
        value = take(name)
        if _informative(value):
            changes.append(_line(label, value))
    if changes:
        groups.append({"title": "Изменения", "icon": "ri-history-line", "kind": "rows", "items": changes})

    utilities = []
    for name, label in _UTILITY_LABELS:
        value = take(name)
        if not value:
            continue
        utilities.append({"label": label, "on": value.casefold() == "да"})
    utilities.sort(key=lambda item: (not item["on"], item["label"]))
    if utilities:
        groups.append({"title": "Коммуникации", "icon": "ri-flashlight-line", "kind": "utilities", "items": utilities})

    texts = []
    for label, name in (
        ("Описание", "Описание"),
        ("Здание", "Сведения о здании"),
        ("Примечание", "Примечание САУМИ"),
        ("Памятник", "Наименование памятника"),
        ("О памятнике", "Сведения о памятнике"),
    ):
        value = take(name)
        if _informative(value):
            texts.append(_line(label, value, wide=True))
    take("Памятник")
    take("Недвижимость")
    take("Здание — недвижимость")
    if texts:
        groups.append({"title": "Текст", "icon": "ri-sticky-note-line", "kind": "text", "items": texts})

    rest = []
    for label, value in facts.items():
        if label in used:
            continue
        text = str(value or "").strip()
        if not _informative(text):
            continue
        rest.append(_line(label, text))
    if rest:
        groups.append({"title": "Прочее", "icon": "ri-list-check", "kind": "rows", "items": rest})
    return {
        "key": link.saumi_key,
        "address": link.seen_address,
        "headline": headline,
        "groups": groups,
    }


_FILL_FIELDS = (
    ("floors", ("Этажность",), "int"),
    ("year_built", ("Год постройки", "Год ввода"), "year"),
    ("total_area_sqm", ("Общая площадь, м²",), "decimal"),
    ("cadastral_number", ("Кадастровый номер здания", "Кадастровый номер объекта"), "text"),
)


def _blank_card_value(value) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and not value.strip()


def _parse_card_value(raw: str, kind: str):
    text = str(raw or "").strip()
    if not text:
        return None
    if kind == "int":
        whole = text.replace(",", ".").split(".", 1)[0]
        if not whole.isdigit():
            return None
        number = int(whole)
        if not 1 <= number <= 100:
            return None
        return number
    if kind == "year":
        years = re.findall(r"\b(1[7-9]\d{2}|20\d{2})\b", text)
        if not years:
            return None
        return int(years[0])
    if kind == "decimal":
        cleaned = text.replace(" ", "").replace(",", ".")
        cleaned = re.sub(r"[^\d.]", "", cleaned)
        try:
            number = Decimal(cleaned)
        except Exception:
            return None
        if number <= 0 or number >= Decimal("1000000"):
            return None
        return number.quantize(Decimal("0.01"))
    if any(char.isdigit() for char in text):
        return text[:64]
    return None


def fill_empty_from_saumi(building, facts: dict) -> list[str]:
    """Пишет в пустые поля карточки значения САУМИ. Заполненные поля не меняет."""
    changed = []
    for field, names, kind in _FILL_FIELDS:
        if not _blank_card_value(getattr(building, field, None)):
            continue
        raw = ""
        for name in names:
            raw = str((facts or {}).get(name) or "").strip()
            if raw:
                break
        parsed = _parse_card_value(raw, kind)
        if parsed is None:
            continue
        setattr(building, field, parsed)
        changed.append(field)
    return changed


def fill_linked_buildings(subsystem) -> dict:
    """Заполняет пустые поля уже связанных домов. Жители и адрес не берутся из САУМИ."""
    from delayu.models_uzhv import UzhvSaumiLink

    counts = {field: 0 for field, _names, _kind in _FILL_FIELDS}
    buildings = 0
    with pulling():
        links = UzhvSaumiLink.objects.filter(
            subsystem=subsystem,
            kind=UzhvSaumiLink.Kind.BUILDING,
            building__isnull=False,
        ).select_related("building")
        for link in links:
            building = link.building
            changed = fill_empty_from_saumi(building, link.snapshot or {})
            if not changed:
                continue
            building.save(update_fields=changed)
            buildings += 1
            for field in changed:
                counts[field] += 1
    return {"buildings": buildings, "fields": counts}


def facts_from(values, labels: list[str]) -> dict:
    facts = {}
    for value, label in zip(values, labels):
        text = present_value(value)
        if text:
            facts[label] = text
    return facts


def fact_expressions(mode: str, building_columns: list[str], object_columns: list[str]) -> list[tuple[str, str]]:
    buildings = {column.upper() for column in building_columns}
    objects = {column.upper() for column in object_columns}
    chosen = []
    for side, column, label in SNAPSHOT_CATALOG:
        if side == "b" and column not in buildings:
            continue
        if side == "o" and column not in objects:
            continue
        if mode == "join":
            alias = "b" if side == "b" else "o"
            chosen.append((f"{alias}.{quote_ident(column)}", label))
        elif mode == "buildings" and side == "b":
            chosen.append((quote_ident(column), label))
        elif mode == "objects" and side == "o":
            chosen.append((quote_ident(column), label))
    return chosen


def resolve_building(address: str, by_key: dict[str, int], by_identity: dict[tuple, list[int]]) -> int | None:
    parsed = parse_house_address(normalize_saumi_address(address))
    if not parsed.name or not parsed.house:
        return None
    found = by_key.get(parsed.key)
    if found:
        return found
    candidates = by_identity.get(parsed.identity, [])
    if len(candidates) == 1:
        return candidates[0]
    return None


def match_buildings(rows: list[dict], by_key: dict[str, int], by_identity: dict[tuple, list[int]]) -> dict:
    linked = []
    seen = set()
    unmatched = skipped = 0
    for row in rows:
        kind = is_residential(row.get("type_name", ""))
        if kind is False:
            skipped += 1
            continue
        building_id = resolve_building(row.get("address", ""), by_key, by_identity)
        key = str(row.get("saumi_key") or "")
        if not building_id or not key or key in seen:
            unmatched += 1
            continue
        seen.add(key)
        linked.append(
            {
                "saumi_key": key[:64],
                "object_key": str(row.get("object_key") or "")[:64],
                "source_table": row.get("source_table") or "BUILDINGS",
                "building_id": building_id,
                "address": str(row.get("address") or "")[:500],
                "snapshot": row.get("snapshot") or {},
            }
        )
    return {
        "linked": linked,
        "unmatched": unmatched,
        "skipped": skipped,
        "residential": len(rows) - skipped,
    }


def ensure_saumi_storage() -> None:
    global _READY
    if _READY:
        return
    from django.db import connection

    from delayu.models_uzhv import (
        UzhvFundEvent,
        UzhvSaumiChange,
        UzhvSaumiLink,
        UzhvSaumiMatch,
        UzhvSaumiPackage,
    )

    models = (UzhvSaumiLink, UzhvSaumiChange, UzhvFundEvent, UzhvSaumiMatch, UzhvSaumiPackage)
    existing = set(connection.introspection.table_names())
    pending = [model for model in models if model._meta.db_table not in existing]
    if pending:
        with connection.schema_editor() as editor:
            for model in pending:
                editor.create_model(model)
    created = {model._meta.db_table for model in pending}
    for model in models:
        if model._meta.db_table in existing and model._meta.db_table not in created:
            _add_missing_columns(model)
    ensure_fund_link_columns()
    _READY = True


def ensure_fund_link_columns() -> None:
    """Колонки связи суда, обращения и учётного дела с домом или квартирой."""
    from django.db import connection

    from delayu.models_uzhv import (
        HousingAppeal,
        HousingCourtCase,
        HousingQueueCase,
        MunicipalBuilding,
        MunicipalPremise,
    )

    building_table = MunicipalBuilding._meta.db_table
    premise_table = MunicipalPremise._meta.db_table
    specs = (
        (HousingCourtCase._meta.db_table, "building_id", building_table),
        (HousingCourtCase._meta.db_table, "premise_id", premise_table),
        (HousingAppeal._meta.db_table, "building_id", building_table),
        (HousingAppeal._meta.db_table, "premise_id", premise_table),
        (HousingQueueCase._meta.db_table, "provided_premise_id", premise_table),
    )
    with connection.cursor() as cursor:
        for table, column, target in specs:
            present = {
                item.name.lower()
                for item in connection.introspection.get_table_description(cursor, table)
            }
            if column in present:
                continue
            cursor.execute(
                f'ALTER TABLE "{table}" ADD COLUMN "{column}" bigint NULL '
                f'REFERENCES "{target}" ("id") ON DELETE SET NULL'
            )
        for table in (HousingCourtCase._meta.db_table, HousingAppeal._meta.db_table):
            present = {
                item.name.lower()
                for item in connection.introspection.get_table_description(cursor, table)
            }
            if "housing_effect" in present:
                continue
            cursor.execute(
                f'ALTER TABLE "{table}" ADD COLUMN "housing_effect" varchar(20) NOT NULL DEFAULT \'\''
            )


def _add_missing_columns(model) -> None:
    from django.db import connection

    with connection.cursor() as cursor:
        present = {
            column.name.lower()
            for column in connection.introspection.get_table_description(cursor, model._meta.db_table)
        }
    missing = [field for field in model._meta.local_fields if field.column.lower() not in present]
    if not missing:
        return
    with connection.schema_editor() as editor:
        for field in missing:
            editor.add_field(model, field)


def queue_contract_for_saumi(contract) -> str:
    """Положительное решение ставится в очередь к связанному объекту. В Oracle эта запись не пишется."""
    if contract is None or not getattr(contract, "premise_id", None):
        return "unlinked"
    ensure_saumi_storage()
    from delayu.models_uzhv import UzhvSaumiChange, UzhvSaumiLink

    link = UzhvSaumiLink.objects.filter(premise_id=contract.premise_id).first()
    if link is None:
        building_id = getattr(getattr(contract, "premise", None), "building_id", None)
        if building_id:
            link = UzhvSaumiLink.objects.filter(building_id=building_id).first()
    if link is None:
        return "unlinked"
    file_title = ""
    if getattr(contract, "pk", None):
        attachment = contract.attachments.order_by("-uploaded_at").first()
        if attachment is not None:
            file_title = (attachment.title or "").strip()
    parts = [
        (contract.universal_number or contract.contract_number or "").strip(),
        str(contract.contract_on or contract.result_on or ""),
        (contract.contract_requisites or "").strip(),
        file_title,
    ]
    summary = " | ".join(part for part in parts if part)[:500]
    if not summary:
        return "empty"
    try:
        pending = UzhvSaumiChange.objects.filter(
            link=link, field_name="privatization_contract", sent_at__isnull=True
        ).first()
        if pending is not None:
            if pending.new_value != summary:
                pending.new_value = summary
                pending.save(update_fields=["new_value"])
            return "queued"
        UzhvSaumiChange.objects.create(
            subsystem_id=link.subsystem_id,
            link=link,
            field_name="privatization_contract",
            old_value="",
            new_value=summary,
        )
    except Exception:
        return "error"
    return "queued"


_HOUSE_BRIEF = (
    "Жилая площадь, м²",
    "Полезная площадь, м²",
    "Вспомогательная площадь, м²",
    "Литера",
    "Уровень",
    "Дата ввода",
    "Кадастровый номер здания",
    "Кадастровый номер основания",
    "Дата кадастрового номера",
    "Тип строения",
    "Материал стен",
    "Назначение",
    "Недвижимость",
    "Не проживать",
    "Дата изменения",
    "Документ изменения",
)
_APARTMENT_BRIEF = (
    "Площадь, м²",
    "Жилая площадь, м²",
    "Полезная площадь, м²",
    "Этаж",
    "Уровень",
    "Кадастровый номер",
    "Кадастровый номер основания",
    "Дата кадастрового номера",
    "Не проживать",
    "Дата изменения",
    "Документ изменения",
)


def saumi_brief_rows(snapshot, *, apartment=False) -> list[dict]:
    facts = snapshot or {}
    rows = []
    for label in _APARTMENT_BRIEF if apartment else _HOUSE_BRIEF:
        value = str(facts.get(label) or "").strip()
        if value:
            rows.append({"label": label, "value": value})
    return rows


def building_saumi_link(building):
    links = building_saumi_links(building)
    return links[0] if links else None


def building_saumi_links(building):
    ensure_saumi_storage()
    from delayu.models_uzhv import UzhvSaumiLink

    return list(
        UzhvSaumiLink.objects.filter(building=building, kind=UzhvSaumiLink.Kind.BUILDING).order_by("id")
    )


def building_saumi_views(building) -> list[dict]:
    views = []
    for link in building_saumi_links(building):
        view = saumi_presentation(link)
        if view:
            views.append(view)
    return views


def building_saumi_key(building) -> str:
    link = building_saumi_link(building)
    return link.saumi_key if link else ""


def remember_before(instance, names: tuple[str, ...]) -> None:
    if is_pulling() or not instance.pk:
        instance._saumi_before = None
        return
    before = type(instance).objects.filter(pk=instance.pk).values(*names).first()
    instance._saumi_before = before


def record_change(instance, names: tuple[str, ...], *, kind: str) -> None:
    """Правка полей карточки больше не становится пакетом для САУМИ."""
    return


def _values(instance, names: tuple[str, ...]) -> dict:
    return {name: getattr(instance, name) for name in names}


def _settings() -> dict:
    password = os.environ.get("UZHV_SAUMI_PASSWORD", "")
    if not password:
        raise SaumiError(
            "Не задан UZHV_SAUMI_PASSWORD. Пароль в репозиторий не записывается."
        )
    return {
        "host": os.environ.get("UZHV_SAUMI_HOST", DEFAULT_HOST),
        "port": int(os.environ.get("UZHV_SAUMI_PORT", str(DEFAULT_PORT))),
        "service": os.environ.get("UZHV_SAUMI_SERVICE", DEFAULT_SERVICE),
        "user": os.environ.get("UZHV_SAUMI_USER", READER).upper(),
        "password": password,
    }


def init_oracle_client() -> None:
    import oracledb

    if not oracledb.is_thin_mode():
        return
    lib = os.environ.get("UZHV_ORACLE_CLIENT", "")
    if not lib and os.path.isdir(ORACLE_CLIENT):
        lib = ORACLE_CLIENT
    if lib:
        oracledb.init_oracle_client(lib_dir=lib)
    else:
        oracledb.init_oracle_client()


def connect_reader():
    import oracledb

    settings = _settings()
    init_oracle_client()
    dsn = oracledb.makedsn(settings["host"], settings["port"], service_name=settings["service"])
    try:
        return oracledb.connect(user=settings["user"], password=settings["password"], dsn=dsn)
    except Exception as exc:
        raise SaumiError(redact(exc, settings["password"])) from None


def connect_admin():
    import oracledb

    password = os.environ.get("UZHV_SAUMI_ADMIN_PASSWORD", "")
    if not password:
        raise SaumiError(
            "Не задан UZHV_SAUMI_ADMIN_PASSWORD. Сеанс администратора Oracle нужен, "
            "чтобы завести учётную запись только на чтение. Пароль в репозиторий не записывается."
        )
    reader = _settings()
    user = os.environ.get("UZHV_SAUMI_ADMIN_USER", "SYS").upper()
    init_oracle_client()
    dsn = oracledb.makedsn(reader["host"], reader["port"], service_name=reader["service"])
    kwargs = {"user": user, "password": password, "dsn": dsn}
    if user == "SYS":
        kwargs["mode"] = oracledb.AUTH_MODE_SYSDBA
    try:
        return oracledb.connect(**kwargs)
    except Exception as exc:
        raise SaumiError(redact(exc, password, reader["password"])) from None


def _columns(connection, table: str) -> list[str]:
    name = quote_ident(table)
    cursor = connection.cursor()
    cursor.execute(f"SELECT * FROM {SCHEMA}.{name} WHERE 1 = 0")
    return [item[0].upper() for item in cursor.description]


def _count(connection, table: str) -> int:
    cursor = connection.cursor()
    cursor.execute(f"SELECT COUNT(*) FROM {SCHEMA}.{quote_ident(table)}")
    return int(cursor.fetchone()[0])


def describe_exchange(connection) -> dict:
    described = {}
    for table in TABLES:
        described[table] = {"columns": _columns(connection, table), "rows": _count(connection, table)}
    return described


def _layout(described: dict) -> dict:
    buildings = described["BUILDINGS"]["columns"]
    objects = described["OBJECTS"]["columns"]
    building_key = pick_column(buildings, KEY_COLUMNS)
    building_address = pick_address(buildings)
    object_key = pick_column(objects, KEY_COLUMNS)
    object_address = pick_address(objects)
    object_fk = pick_column(buildings, OBJECT_COLUMNS)
    unfit = "DO_NOT_LIVE" if "DO_NOT_LIVE" in {column.upper() for column in buildings} else ""
    if building_address and building_key:
        return {
            "mode": "buildings",
            "key": building_key,
            "address": building_address,
            "type_name": pick_column(buildings, TYPE_COLUMNS, ("TYPE", "VID", "NAZN")),
            "type_side": "b",
            "object_key": object_fk if object_fk and object_fk != building_key else "",
            "exclude_unfit": unfit,
        }
    object_type = pick_column(objects, TYPE_COLUMNS, ("TYPE", "VID", "NAZN"))
    building_type = pick_column(buildings, TYPE_COLUMNS, ("TYPE", "VID", "NAZN"))
    if object_address and object_key and object_fk:
        return {
            "mode": "join",
            "key": building_key or object_fk,
            "address": object_address,
            "object_key": object_key,
            "building_fk": object_fk,
            "type_name": object_type or building_type,
            "type_side": "o" if object_type else "b",
            "exclude_unfit": unfit,
        }
    if object_address and object_key:
        return {
            "mode": "objects",
            "key": object_key,
            "address": object_address,
            "type_name": object_type,
            "type_side": "o",
            "object_key": "",
            "exclude_unfit": "",
        }
    raise SaumiError(
        "В OBJECTS и BUILDINGS не найдены столбцы ключа и адреса: "
        + ", ".join(buildings)
        + " | "
        + ", ".join(objects)
    )


def _house_query(layout: dict, facts: list[tuple[str, str]], *, paged: bool) -> tuple[str, str]:
    key = quote_ident(layout["key"])
    address = quote_ident(layout["address"])
    type_name = quote_ident(layout["type_name"]) if layout.get("type_name") else ""
    unfit = quote_ident(layout["exclude_unfit"]) if layout.get("exclude_unfit") else ""
    fact_sql = "".join(f", {expr} AS F{index}" for index, (expr, _label) in enumerate(facts))
    after = f" AND {key} > :last" if paged else ""
    if layout["mode"] == "buildings":
        type_sql = type_name if type_name else "''"
        object_sql = quote_ident(layout["object_key"]) if layout.get("object_key") else "''"
        unfit_sql = f" AND NVL({unfit}, 'N') <> 'Y'" if unfit else ""
        inner = (
            f"SELECT {key} AS SAUMI_KEY, {address} AS HOUSE_ADDRESS, {type_sql} AS TYPE_NAME, "
            f"{object_sql} AS OBJECT_KEY{fact_sql} "
            f"FROM {SCHEMA}.BUILDINGS WHERE {address} IS NOT NULL{unfit_sql}{after} "
            f"ORDER BY {key}"
        )
        source = "BUILDINGS"
    elif layout["mode"] == "join":
        side = "o" if layout.get("type_side") == "o" else "b"
        type_sql = f"{side}.{type_name}" if type_name else "''"
        unfit_sql = f" AND NVL(b.{unfit}, 'N') <> 'Y'" if unfit else ""
        after_join = f" AND b.{key} > :last" if paged else ""
        inner = (
            f"SELECT b.{key} AS SAUMI_KEY, o.{address} AS HOUSE_ADDRESS, {type_sql} AS TYPE_NAME, "
            f"o.{quote_ident(layout['object_key'])} AS OBJECT_KEY{fact_sql} "
            f"FROM {SCHEMA}.BUILDINGS b JOIN {SCHEMA}.OBJECTS o "
            f"ON o.{quote_ident(layout['object_key'])} = b.{quote_ident(layout['building_fk'])} "
            f"WHERE o.{address} IS NOT NULL{unfit_sql}{after_join} ORDER BY b.{key}"
        )
        source = "BUILDINGS"
    else:
        type_sql = type_name if type_name else "''"
        inner = (
            f"SELECT {key} AS SAUMI_KEY, {address} AS HOUSE_ADDRESS, {type_sql} AS TYPE_NAME, "
            f"'' AS OBJECT_KEY{fact_sql} "
            f"FROM {SCHEMA}.OBJECTS WHERE {address} IS NOT NULL{after} ORDER BY {key}"
        )
        source = "OBJECTS"
    bound = ":page" if paged else ":scan"
    return f"SELECT * FROM ({inner}) WHERE ROWNUM <= {bound}", source


def _rows_from(cursor, source: str, labels: list[str]) -> list[dict]:
    rows = []
    for record in cursor:
        rows.append(
            {
                "saumi_key": "" if record[0] is None else str(record[0]),
                "address": "" if record[1] is None else str(record[1]),
                "type_name": "" if record[2] is None else str(record[2]),
                "object_key": "" if record[3] is None else str(record[3]),
                "source_table": source,
                "snapshot": facts_from(record[4:], labels),
            }
        )
    return rows


def _select_houses(connection, layout: dict, scan: int, building_columns: list[str], object_columns: list[str]) -> list[dict]:
    facts = fact_expressions(layout["mode"], building_columns, object_columns)
    labels = [label for _expr, label in facts]
    sql, source = _house_query(layout, facts, paged=scan <= 0)
    cursor = connection.cursor()
    cursor.arraysize = 500
    if scan > 0:
        cursor.execute(sql, {"scan": max(1, min(int(scan), 30000))})
        return _rows_from(cursor, source, labels)
    rows = []
    last_id = 0
    page = 2000
    while len(rows) < 30000:
        cursor.execute(sql, {"last": last_id, "page": page})
        batch = _rows_from(cursor, source, labels)
        if not batch:
            break
        rows.extend(batch)
        last_id = int(Decimal(str(batch[-1]["saumi_key"])))
        if len(batch) < page:
            break
    return rows


def _building_index(subsystem) -> tuple[dict[str, int], dict[tuple, list[int]]]:
    from delayu.models_uzhv import MunicipalBuilding

    by_key: dict[str, int] = {}
    by_identity: dict[tuple, list[int]] = {}
    for building in MunicipalBuilding.objects.filter(subsystem=subsystem).only("id", "address", "address_key"):
        if building.address_key:
            by_key[building.address_key] = building.pk
        parsed = parse_house_address(building.address)
        if parsed.name and parsed.house:
            by_identity.setdefault(parsed.identity, []).append(building.pk)
    return by_key, by_identity


def create_reader() -> str:
    """Учётная запись с CREATE SESSION и SELECT только на три таблицы жилфонда."""
    settings = _settings()
    user = quote_ident(settings["user"])
    secret = password_literal(settings["password"])
    connection = connect_admin()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT COUNT(*) FROM all_users WHERE username = :name", {"name": user})
        exists = int(cursor.fetchone()[0]) > 0
        if not exists:
            cursor.execute(
                f"CREATE USER {user} IDENTIFIED BY {secret} "
                "DEFAULT TABLESPACE USERS TEMPORARY TABLESPACE TEMP ACCOUNT UNLOCK"
            )
        for table in TABLES:
            cursor.execute(f"GRANT SELECT ON {SCHEMA}.{table} TO {user}")
        cursor.execute(f"GRANT CREATE SESSION TO {user}")
        connection.commit()
    except Exception as exc:
        raise SaumiError(redact(exc, settings["password"], os.environ.get("UZHV_SAUMI_ADMIN_PASSWORD", ""))) from None
    finally:
        connection.close()
    if exists:
        return f"Учётная запись {user} уже была. Пароль не менялся. Чтение выдано на {', '.join(TABLES)}."
    return f"Создана учётная запись {user} только на чтение {SCHEMA}.{', '.join(TABLES)}."


def pull_buildings(subsystem, *, limit: int = 25, scan: int = 300) -> dict:
    """Связать дома САУМИ с уже существующими домами УЖВ и сохранить снимок рядом.

    Поля карточки (адрес, площадь, этажность, год, жильцы, договоры) не меняются.
    Новые дома не создаются. limit и scan не больше нуля — забрать все найденные пары.
    """
    from django.utils import timezone

    limit = int(limit)
    unbounded = limit <= 0
    if not unbounded:
        limit = min(limit, 30000)
    ensure_saumi_storage()
    from delayu.models_uzhv import UzhvSaumiLink

    connection = connect_reader()
    try:
        described = describe_exchange(connection)
        layout = _layout(described)
        rows = _select_houses(
            connection,
            layout,
            int(scan),
            described["BUILDINGS"]["columns"],
            described["OBJECTS"]["columns"],
        )
    finally:
        connection.close()
    by_key, by_identity = _building_index(subsystem)
    matched = match_buildings(rows, by_key, by_identity)
    already = duplicates = refreshed = 0
    stored = []
    now = timezone.now()
    existing = list(
        UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.BUILDING)
    )
    by_saumi = {row.saumi_key: row for row in existing}
    taken = {row.building_id: row.saumi_key for row in existing}
    pending_update = []
    pending_create = []
    with pulling():
        for item in matched["linked"]:
            current = by_saumi.get(item["saumi_key"])
            if current is not None:
                if current.building_id != item["building_id"]:
                    already += 1
                    continue
                current.object_key = item["object_key"]
                current.seen_address = item["address"]
                current.snapshot = item["snapshot"] or None
                current.pulled_at = now
                pending_update.append(current)
                refreshed += 1
                continue
            if len(pending_create) >= limit and not unbounded:
                continue
            owner = taken.get(item["building_id"])
            if owner and owner != item["saumi_key"]:
                duplicates += 1
                continue
            pending_create.append(
                UzhvSaumiLink(
                    subsystem=subsystem,
                    kind=UzhvSaumiLink.Kind.BUILDING,
                    saumi_key=item["saumi_key"],
                    object_key=item["object_key"],
                    source_table=item["source_table"],
                    building_id=item["building_id"],
                    seen_address=item["address"],
                    snapshot=item["snapshot"] or None,
                    pulled_at=now,
                )
            )
            taken[item["building_id"]] = item["saumi_key"]
            stored.append(item)
        from django.db import transaction

        with transaction.atomic():
            if pending_update:
                UzhvSaumiLink.objects.bulk_update(
                    pending_update,
                    ["object_key", "seen_address", "snapshot", "pulled_at"],
                    batch_size=500,
                )
            if pending_create:
                UzhvSaumiLink.objects.bulk_create(pending_create, batch_size=500)
        card_fill = fill_linked_buildings(subsystem)
    filled = sum(1 for item in stored if item.get("snapshot")) + sum(
        1 for row in pending_update if row.snapshot
    )
    return {
        "tables": {name: described[name]["rows"] for name in TABLES},
        "columns": {name: described[name]["columns"] for name in TABLES},
        "source": layout["mode"],
        "scanned": len(rows),
        "residential": matched["residential"],
        "skipped": matched["skipped"],
        "unmatched": matched["unmatched"],
        "already": already,
        "duplicates": duplicates,
        "refreshed": refreshed,
        "filled": filled,
        "card_fill": card_fill,
        "linked": len(stored),
        "sample": stored[:5] or [
            {
                "saumi_key": row.saumi_key,
                "address": row.seen_address,
            }
            for row in pending_update[:5]
        ],
    }

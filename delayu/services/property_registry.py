"""Справочники и правила реестра муниципального имущества (приказ Минфина России № 163н)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.db import transaction

from delayu.models_property import PropertyCounter, PropertyObject

K = PropertyObject.Kind

SECTIONS = {
    "1": "Раздел 1. Недвижимое имущество",
    "2": "Раздел 2. Движимое и иное имущество",
}

SUBSECTIONS = {
    "1.1": "Земельные участки",
    "1.2": "Здания, сооружения, ОНС, ЕНК",
    "1.3": "Помещения, машино-места",
    "1.4": "Воздушные и морские суда, суда внутреннего плавания",
    "2.1": "Акции",
    "2.2": "Доли (вклады) в уставных капиталах",
    "2.3": "Движимое имущество",
    "2.4": "Доли в праве общей долевой собственности",
}

KIND_SUBSECTION = {
    K.LAND: "1.1",
    K.BUILDING: "1.2",
    K.STRUCTURE: "1.2",
    K.UNFINISHED: "1.2",
    K.ENK: "1.2",
    K.PREMISE: "1.3",
    K.PARKING: "1.3",
    K.VESSEL: "1.4",
    K.SHARES: "2.1",
    K.STAKE: "2.2",
    K.MOVABLE: "2.3",
    K.VEHICLE: "2.3",
    K.COMMON_SHARE: "2.4",
}

REAL_ESTATE_KINDS = frozenset(k for k, s in KIND_SUBSECTION.items() if s.startswith("1."))
CADASTRAL_RE = re.compile(r"^\d{2}:\d{2}:\d{6,7}:\d{1,9}$")

LAND_CATEGORIES = (
    ("settlements", "Земли населённых пунктов"),
    ("agricultural", "Земли сельскохозяйственного назначения"),
    ("industry", "Земли промышленности, энергетики, транспорта и иного назначения"),
    ("protected", "Земли особо охраняемых территорий и объектов"),
    ("forest", "Земли лесного фонда"),
    ("water", "Земли водного фонда"),
    ("reserve", "Земли запаса"),
)


@dataclass(frozen=True)
class Attr:
    code: str
    label: str
    type: str = "str"
    choices: tuple = ()


KIND_ATTRS: dict[str, tuple[Attr, ...]] = {
    K.LAND: (
        Attr("category", "Категория земель", "choice", LAND_CATEGORIES),
        Attr("boundaries_established", "Границы установлены", "bool"),
    ),
    K.BUILDING: (
        Attr("inventory_number", "Инвентарный номер"),
        Attr("floors", "Этажность", "int"),
        Attr("underground_floors", "Подземных этажей", "int"),
        Attr("year_built", "Год ввода в эксплуатацию", "int"),
        Attr("wall_material", "Материал стен"),
    ),
    K.STRUCTURE: (
        Attr("inventory_number", "Инвентарный номер"),
        Attr("structure_type", "Тип сооружения"),
        Attr("year_built", "Год ввода в эксплуатацию", "int"),
    ),
    K.UNFINISHED: (
        Attr("readiness_pct", "Степень готовности, %", "int"),
        Attr("planned_purpose", "Проектируемое назначение"),
    ),
    K.ENK: (Attr("composition", "Состав комплекса"),),
    K.PREMISE: (
        Attr("building_cadastral", "Кадастровый номер здания"),
        Attr("floor", "Этаж"),
        Attr("premise_number", "Номер помещения"),
    ),
    K.PARKING: (
        Attr("building_cadastral", "Кадастровый номер здания"),
        Attr("parking_number", "Номер машино-места"),
    ),
    K.VESSEL: (
        Attr("vessel_type", "Тип судна"),
        Attr("imo_number", "Идентификационный номер"),
        Attr("registry_port", "Порт (место) регистрации"),
        Attr("year_built", "Год постройки", "int"),
    ),
    K.SHARES: (
        Attr("issuer_name", "Эмитент"),
        Attr("issuer_inn", "ИНН эмитента"),
        Attr("share_type", "Категория акций"),
        Attr("share_count", "Количество акций, шт.", "int"),
        Attr("nominal", "Номинальная стоимость акции, руб.", "decimal"),
    ),
    K.STAKE: (
        Attr("company_name", "Хозяйственное общество"),
        Attr("company_inn", "ИНН общества"),
        Attr("stake_percent", "Размер доли, %", "decimal"),
        Attr("nominal", "Номинальная стоимость доли, руб.", "decimal"),
    ),
    K.MOVABLE: (
        Attr("inventory_number", "Инвентарный номер"),
        Attr("manufacturer", "Производитель"),
        Attr("year_built", "Год выпуска", "int"),
    ),
    K.VEHICLE: (
        Attr("brand_model", "Марка, модель"),
        Attr("vin", "VIN"),
        Attr("reg_plate", "Государственный регистрационный знак"),
        Attr("year_built", "Год выпуска", "int"),
    ),
    K.COMMON_SHARE: (
        Attr("share_size", "Размер доли"),
        Attr("base_object", "Объект, в праве на который доля"),
        Attr("other_owners", "Иные участники долевой собственности"),
    ),
}


def subsection_for(kind: str) -> str:
    return KIND_SUBSECTION[kind]


def kind_attrs(kind: str) -> tuple[Attr, ...]:
    return KIND_ATTRS.get(kind, ())


def attr_label(kind: str, code: str) -> str:
    for attr in kind_attrs(kind):
        if attr.code == code:
            return attr.label
    return code


def attr_display(kind: str, code: str, value) -> str:
    if value in (None, ""):
        return ""
    for attr in kind_attrs(kind):
        if attr.code == code:
            if attr.type == "bool":
                return "да" if value else "нет"
            if attr.type == "choice":
                return dict(attr.choices).get(value, value)
    return str(value)


def next_reg_number(subsystem, subsection: str) -> str:
    """Реестровый номер вида «1.2-000017»: сквозной в пределах подраздела."""
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(
            subsystem=subsystem, key=f"reg:{subsection}"
        )
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"{subsection}-{counter.value:06d}"


def next_extract_number(subsystem, year: int) -> str:
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(
            subsystem=subsystem, key=f"extract:{year}"
        )
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"В-{year}-{counter.value:05d}"

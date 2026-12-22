"""Один адрес дома — одна строка жилфонда.

Ключ дома: тип улицы, порядковый номер проезда, название, дом и корпус.
Литер и округ хранятся на этой же строке и не заводят второй адрес.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

OKRUG_RE = re.compile(
    r",?\s*(западный|карасунский|прикубанский|центральный)\s+округ\b",
    re.I,
)
LITER_RE = re.compile(r"\bлитер[аы]?\s*(.+)$", re.I)
ORDINAL_RE = re.compile(
    r"\b(\d+)\s*[-–]?\s*(ый|ой|ая|ое|ья|му|мой|й|я|е)\b",
    re.I,
)
TYPE_RE = re.compile(
    r"\b(проспект|пр-т|проезд|переулок|улица|бульвар|площадь|микрорайон|"
    r"поселок|посёлок|хутор|сквер|площа|площ|ул|пер|пр|бул|пл|мкр|пос|хут|п)\b\.?",
    re.I,
)
HOUSE_RE = re.compile(
    r"(?:д\.|дом\s*№|дом|,)?\s*"
    r"(\d+(?:/\d+)*)"
    r"(?:(?:\s*/\s*|\s*[\"«]+)?\s*([а-яa-z])[\"»]*)?"
    r"(?:\s*(?:корп(?:ус)?\.?|кор\.?|к\.)\s*(\d*[а-яa-z]?))?\s*$",
    re.I,
)
WORD_RE = re.compile(r"[0-9a-zа-яё]+(?:-[0-9a-zа-яё]+)*", re.I)

TYPE_CODE = {
    "проспект": "пр-т",
    "пр-т": "пр-т",
    "проезд": "пр",
    "переулок": "пер",
    "улица": "ул",
    "бульвар": "бул",
    "площадь": "пл",
    "микрорайон": "мкр",
    "поселок": "п",
    "посёлок": "п",
    "хутор": "хут",
    "сквер": "скв",
    "площа": "пл",
    "площ": "пл",
    "ул": "ул",
    "пер": "пер",
    "пр": "пр",
    "бул": "бул",
    "пл": "пл",
    "мкр": "мкр",
    "пос": "п",
    "хут": "хут",
    "п": "п",
}
TYPE_LABEL = {
    "ул": "ул.",
    "пер": "пер.",
    "пр": "пр.",
    "пр-т": "пр-т",
    "бул": "бул.",
    "пл": "пл.",
    "мкр": "мкр.",
    "п": "п.",
    "хут": "хут.",
    "скв": "скв.",
}
ORDINAL_SUFFIX = {
    "ый": "й",
    "ой": "й",
    "ая": "я",
    "ое": "е",
    "ья": "я",
    "му": "й",
    "мой": "й",
    "й": "й",
    "я": "я",
    "е": "е",
}
DISTRICT_LABEL = {
    "западный": "Западный",
    "карасунский": "Карасунский",
    "прикубанский": "Прикубанский",
    "центральный": "Центральный",
}


@dataclass
class HouseAddress:
    type_code: str = ""
    ordinal: str = ""
    name: str = ""
    house: str = ""
    corpus: str = ""
    liter: str = ""
    district: str = ""
    raw: str = ""

    @property
    def identity(self) -> tuple:
        return (self.type_code, self.ordinal, self.name, self.house, self.corpus)

    @property
    def key(self) -> str:
        if not self.name or not self.house:
            fallback = " ".join(WORD_RE.findall(self.raw.lower().replace("ё", "е")))
            return f"raw|{fallback}"[:300]
        return "|".join(
            (
                self.type_code,
                self.ordinal,
                self.name,
                self.house,
                self.corpus,
                self.district,
            )
        )[:300]

    def display(self) -> str:
        if not self.name or not self.house:
            return " ".join(self.raw.split())[:500]
        street = " ".join(
            part
            for part in (
                TYPE_LABEL.get(self.type_code, ""),
                self.ordinal,
                _title_ru(self.name),
            )
            if part
        )
        house = f"д. {self.house}"
        if self.corpus:
            house += f" корп. {self.corpus}"
        if self.liter:
            house += " литер " + ", ".join(part.upper() for part in self.liter.split())
        address = f"{street}, {house}" if street else house
        district = DISTRICT_LABEL.get(self.district, "")
        if district:
            address += f", {district} округ"
        return address[:500]


def split_address(value: str) -> dict:
    """Улица, дом и округ в том же виде, что и поля заявления."""
    parsed = parse_house_address(value)
    street = " ".join(
        part
        for part in (
            TYPE_LABEL.get(parsed.type_code, ""),
            parsed.ordinal,
            _title_ru(parsed.name) if parsed.name else "",
        )
        if part
    )
    house = f"д. {parsed.house}" if parsed.house else ""
    if parsed.corpus:
        house += f" корп. {parsed.corpus}"
    if parsed.liter:
        house += " литер " + parsed.liter
    okrug = DISTRICT_LABEL.get(parsed.district, "")
    if okrug:
        okrug += " округ"
    return {
        "street": street,
        "house": house,
        "okrug": okrug,
        "name": parsed.name,
        "type_code": parsed.type_code,
        "ordinal": parsed.ordinal,
        "house_no": parsed.house,
        "corpus": parsed.corpus,
        "liter": parsed.liter,
    }


def _fold_address(value: str) -> str:
    return " ".join((value or "").replace("ё", "е").replace("Ё", "Е").casefold().split())


def _as_house_line(value: str) -> str:
    text = " ".join((value or "").split())
    if not text:
        return ""
    probe = parse_house_address(text)
    if probe.house:
        return text
    return "д. " + text


def streets_alike(left: str, right: str) -> bool:
    """«Фадеева» и «ул. Фадеева» — одна улица. Разный тип или номер проезда — нет."""
    one = split_address(_as_house_line(left) if parse_house_address(left).house else left + ", д. 1")
    other = split_address(_as_house_line(right) if parse_house_address(right).house else right + ", д. 1")
    if not one["name"] or not other["name"] or one["name"] != other["name"] or one["ordinal"] != other["ordinal"]:
        return False
    if one["type_code"] and other["type_code"] and one["type_code"] != other["type_code"]:
        return False
    return True


def houses_alike(label: str, query: str) -> bool:
    """Пустой запрос подходит любому дому. «429» подходит к «д. 429/3», но не к «д. 14»."""
    if not " ".join((query or "").split()):
        return True
    have = split_address(_as_house_line(label))
    want = split_address(_as_house_line(query))
    if not want["house_no"] or not have["house_no"]:
        return _fold_address(query) in _fold_address(label)
    if have["house_no"] == want["house_no"]:
        if want["corpus"] and want["corpus"] != have["corpus"]:
            return False
        if want["liter"] and want["liter"] != have["liter"]:
            return False
        return True
    return have["house_no"].startswith(want["house_no"] + "/")


def street_options(rows: list[dict], query: str) -> list[dict]:
    needle = _fold_address(query)
    grouped: dict[str, dict] = {}
    for row in rows:
        street = row.get("street") or ""
        if not street or needle not in _fold_address(street):
            continue
        bucket = grouped.setdefault(_fold_address(street), {"street": street, "houses": {}})
        house = row.get("house") or ""
        if house:
            bucket["houses"][_fold_address(house) + "|" + _fold_address(row.get("okrug") or "")] = {
                "house": house,
                "okrug": row.get("okrug") or "",
            }
    options = []
    for bucket in grouped.values():
        houses = list(bucket["houses"].values())
        option = {"label": bucket["street"], "street": bucket["street"], "house": "", "okrug": ""}
        if len(houses) == 1:
            option["house"] = houses[0]["house"]
            option["okrug"] = houses[0]["okrug"]
        options.append(option)
    options.sort(key=lambda item: item["label"])
    return options


def house_options(rows: list[dict], street: str, query: str) -> list[dict]:
    found: dict[str, dict] = {}
    for row in rows:
        house = row.get("house") or ""
        if not house or not streets_alike(row.get("street") or "", street) or not houses_alike(house, query):
            continue
        found[_fold_address(house) + "|" + _fold_address(row.get("okrug") or "")] = {
            "label": house,
            "street": row.get("street") or street,
            "house": house,
            "okrug": row.get("okrug") or "",
        }
    options = list(found.values())
    options.sort(key=lambda item: item["label"])
    return options


def parse_house_address(value: str) -> HouseAddress:
    raw = " ".join(str(value or "").replace("ё", "е").replace("Ё", "Е").split())
    raw = raw.strip(" .,;*")
    parsed = HouseAddress(raw=raw)
    text = raw
    district = OKRUG_RE.search(text)
    if district:
        parsed.district = district.group(1).lower()
        text = (text[: district.start()] + " " + text[district.end() :]).strip(" ,")
    liter = LITER_RE.search(text)
    if liter:
        parsed.liter = " ".join(WORD_RE.findall(liter.group(1).lower().replace("ё", "е")))
        text = text[: liter.start()].strip(" ,")
    text = re.sub(r"\s+литер[аы]?\s*$", "", text, flags=re.I).strip(" ,")
    text = re.sub(r"\s+корпус\s*$", "", text, flags=re.I).strip(" ,")
    several = re.search(
        r"(\d+(?:/\d+)*)\s+([А-ЯA-Z][А-ЯA-Z0-9]*(?:\s*,\s*[А-ЯA-Z][А-ЯA-Z0-9]*)*)\s*$",
        text,
    )
    house = None
    if several and not parsed.liter:
        parsed.house = several.group(1)
        parsed.liter = " ".join(WORD_RE.findall(several.group(2).lower().replace("ё", "е")))
        text = text[: several.start()].strip(" ,")
    else:
        house = HOUSE_RE.search(text)
    if house and house.group(1) and house.group(1) != "0":
        parsed.house = house.group(1)
        if house.group(2) and not parsed.liter:
            parsed.liter = house.group(2).lower()
        if house.group(3):
            parsed.corpus = house.group(3).lower()
        text = text[: house.start()].strip(" ,")
    ordinal = ORDINAL_RE.search(text)
    if ordinal:
        suffix = ORDINAL_SUFFIX.get(ordinal.group(2).lower(), ordinal.group(2).lower())
        parsed.ordinal = f"{ordinal.group(1)}-{suffix}"
        text = (text[: ordinal.start()] + " " + text[ordinal.end() :]).strip()
    types = list(TYPE_RE.finditer(text))
    if len(types) == 1:
        parsed.type_code = TYPE_CODE.get(types[0].group(1).lower().replace("ё", "е"), "")
        text = (text[: types[0].start()] + " " + text[types[0].end() :]).strip()
    words = [
        word
        for word in WORD_RE.findall(text.lower().replace("ё", "е"))
        if word not in {"им", "имени"}
    ]
    parsed.name = " ".join(words)
    return parsed


def assign_identity_keys(items: list[HouseAddress]) -> dict[int, str]:
    """Ключ после выравнивания типа и округа. Разные округа остаются разными домами."""
    align_house_addresses(items)
    return {item.row_id: item.key for item in items}


def align_house_addresses(items: list[HouseAddress]) -> None:
    """Пустой тип или округ подтягивается, если у того же дома он уже известен."""
    groups: dict[tuple, list[HouseAddress]] = {}
    for item in items:
        if not item.name or not item.house:
            continue
        groups.setdefault((item.ordinal, item.name, item.house, item.corpus), []).append(item)
    for group in groups.values():
        types = {item.type_code for item in group if item.type_code}
        districts = {item.district for item in group if item.district}
        liters = []
        for item in group:
            for part in item.liter.split():
                if part not in liters:
                    liters.append(part)
        shared_type = next(iter(types)) if len(types) == 1 else ""
        shared_district = next(iter(districts)) if len(districts) == 1 else ""
        for item in group:
            if shared_type and not item.type_code:
                item.type_code = shared_type
            if len(types) > 1:
                continue
            if shared_district and not item.district:
                item.district = shared_district
            if liters:
                item.liter = " ".join(liters)


def unify_house_addresses() -> dict[str, int]:
    """Склеивает повторы одного дома и записывает общий адрес."""
    from django.db import transaction

    from delayu.models_uzhv import (
        HousingContract,
        HousingInspection,
        HousingInspectionOrder,
        HousingPersonalAccount,
        HousingPersonalAccountMember,
        MunicipalBuilding,
        MunicipalPremise,
    )

    buildings = list(MunicipalBuilding.objects.all())
    parsed = []
    by_id = {}
    for building in buildings:
        item = parse_house_address(building.address)
        item.row_id = building.pk
        parsed.append(item)
        by_id[building.pk] = building
    keys = assign_identity_keys(parsed)
    grouped: dict[tuple, list] = {}
    for item in parsed:
        grouped.setdefault((by_id[item.row_id].subsystem_id, keys[item.row_id]), []).append(item)

    merged = removed = 0
    with transaction.atomic():
        premise_counts = {
            row["building_id"]: row["n"]
            for row in MunicipalPremise.objects.values("building_id").annotate(n=models_count())
        }
        for group in grouped.values():
            keeper_item = max(
                group,
                key=lambda item: _keeper_rank(by_id[item.row_id], premise_counts),
            )
            keeper = by_id[keeper_item.row_id]
            for item in group:
                if item.row_id == keeper.pk:
                    continue
                other = by_id[item.row_id]
                _absorb_building(keeper, other)
                _move_children(
                    keeper,
                    other,
                    MunicipalPremise,
                    HousingContract,
                    HousingPersonalAccount,
                    HousingPersonalAccountMember,
                    HousingInspection,
                    HousingInspectionOrder,
                )
                other.delete()
                removed += 1
            keeper.address = keeper_item.display()
            keeper.address_key = keys[keeper_item.row_id]
            keeper.save()
            merged += 1
    return {"houses": merged, "removed": removed}


def models_count():
    from django.db.models import Count

    return Count("id")


def _keeper_rank(building, premise_counts) -> tuple:
    notes = building.notes or ""
    from_register = "Источник: UGV" in notes
    return (premise_counts.get(building.pk, 0), 1 if from_register else 0, -building.pk)


def _absorb_building(keeper, other) -> None:
    from delayu.models_uzhv import MunicipalBuilding

    if (
        other.condition == MunicipalBuilding.Condition.EMERGENCY
        or keeper.condition == MunicipalBuilding.Condition.EMERGENCY
    ):
        keeper.condition = MunicipalBuilding.Condition.EMERGENCY
    elif other.condition == MunicipalBuilding.Condition.RENOVATION:
        keeper.condition = MunicipalBuilding.Condition.RENOVATION
    if other.in_resettlement_program:
        keeper.in_resettlement_program = True
    if other.in_reconstruction_zone:
        keeper.in_reconstruction_zone = True
    if other.reconstruction_program and (
        not keeper.reconstruction_program or "перечень аварийных" in (other.notes or "")
    ):
        keeper.reconstruction_program = other.reconstruction_program
        keeper.reconstruction_since = other.reconstruction_since or keeper.reconstruction_since
    extra = (other.notes or "").strip()
    if extra and extra not in (keeper.notes or ""):
        keeper.notes = f"{(keeper.notes or '').rstrip()}\n{extra}".strip()
    for field in (
        "cadastral_number",
        "floors",
        "year_built",
        "total_area_sqm",
        "residents_count",
        "latitude",
        "longitude",
        "reconstruction_program",
    ):
        if getattr(keeper, field) in (None, "") and getattr(other, field) not in (None, ""):
            setattr(keeper, field, getattr(other, field))


def _move_children(
    keeper,
    other,
    premise_model,
    contract_model,
    account_model,
    member_model,
    inspection_model,
    order_model,
) -> None:
    existing = {
        premise.number: premise.pk
        for premise in premise_model.objects.filter(building_id=keeper.pk)
    }
    for premise in list(premise_model.objects.filter(building_id=other.pk)):
        target_id = existing.get(premise.number)
        if target_id is None:
            premise.building_id = keeper.pk
            premise.save(update_fields=["building"])
            existing[premise.number] = premise.pk
            continue
        contract_model.objects.filter(premise_id=premise.pk).update(premise_id=target_id)
        target_account = account_model.objects.filter(premise_id=target_id).first()
        for account in list(account_model.objects.filter(premise_id=premise.pk)):
            if target_account is None:
                account.premise_id = target_id
                account.save(update_fields=["premise"])
                target_account = account
            else:
                member_model.objects.filter(account_id=account.pk).update(account_id=target_account.pk)
                account.delete()
        premise.delete()
    inspection_model.objects.filter(building_id=other.pk).update(building_id=keeper.pk)
    order_model.objects.filter(building_id=other.pk).update(building_id=keeper.pk)


def _title_ru(value: str) -> str:
    words = []
    for word in value.split():
        pieces = []
        for piece in word.split("-"):
            if piece and piece[0].isalpha():
                pieces.append(piece[:1].upper() + piece[1:])
            else:
                pieces.append(piece)
        words.append("-".join(pieces))
    return " ".join(words)

"""Одна форма уже загруженных данных: имена, квартиры, адрес регистрации.

Ключ дома не пересчитывается заново. Адрес жильца подставляется из строки
жилфонда, номер квартиры сохраняется.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Count, Q

from delayu.services.uzhv_address import (
    parse_house_address,
    _absorb_building,
    _move_children,
)

FLAT_RE = re.compile(
    r"\bкв\.?\s*((?:\d+(?:/\d+)?[а-яa-z]?)(?:\s*,\s*\d+(?:/\d+)?[а-яa-z]?)*)",
    re.I,
)
ROOM_RE = re.compile(r"\bком\.?\s*((?:\d+)(?:\s*,\s*\d+)*)", re.I)
PAREN_RE = re.compile(r"\([^)]*\)")
ABBR_RE = re.compile(r",?\s*\b(ЦВО|КВО|ПВО|ЗВО)\b", re.I)
CITY_GLUE_RE = re.compile(r"^(ул\.)\s+Г\s+Краснодар\s+", re.I)
INITIALS_RE = re.compile(r"(?:[а-яёa-z]\.)+", re.I)
GLUED_INITIALS_RE = re.compile(r"^((?:[а-яёa-z]\.)+)([а-яёa-z].*)$", re.I)
OKRUG_TAIL_RE = re.compile(
    r",\s*(Западный|Карасунский|Прикубанский|Центральный)\s+округ\s*$"
)
OKRUG_ABBR = {
    "цво": "центральный",
    "кво": "карасунский",
    "пво": "прикубанский",
    "зво": "западный",
}
LOOSE_ABBREV = {
    "ул",
    "пер",
    "пр",
    "пр-т",
    "бул",
    "пл",
    "мкр",
    "д",
    "кв",
    "ком",
    "корп",
    "кор",
    "литер",
    "г",
    "цво",
    "кво",
    "пво",
    "зво",
}


@dataclass
class HouseHit:
    id: int
    address: str
    district: str
    premises: int


def normalize_person_name(value: str) -> str:
    text = " ".join(str(value or "").split())
    if not text or text in {"—", "-"}:
        return text
    if text.casefold() == "не указано":
        return "Не указано"
    words = []
    for word in text.split():
        words.append(_person_token(word))
    return " ".join(words)


def split_registration(value: str) -> tuple[str, list[str], list[str], str]:
    """Улица без квартиры и скобок, список квартир, комнаты, подсказка округа."""
    text = " ".join(str(value or "").split())
    flats: list[str] = []
    rooms: list[str] = []

    def take_flats(match: re.Match) -> str:
        flats.extend(re.findall(r"\d+(?:/\d+)?[а-яa-z]?", match.group(1), flags=re.I))
        return " "

    def take_rooms(match: re.Match) -> str:
        rooms.extend(re.findall(r"\d+", match.group(1)))
        return " "

    text = FLAT_RE.sub(take_flats, text)
    text = ROOM_RE.sub(take_rooms, text)
    text = PAREN_RE.sub(" ", text)
    hint = ""
    abbr = ABBR_RE.search(text)
    if abbr:
        hint = OKRUG_ABBR[abbr.group(1).casefold()]
        text = ABBR_RE.sub(" ", text)
    text = " ".join(text.split()).strip(" ,")
    return text, flats, rooms, hint


def address_fingerprint(value: str) -> tuple:
    parsed = parse_house_address(value)
    words = set(_identity_name(parsed.name).split())
    if parsed.type_code:
        words.add(parsed.type_code)
    return (parsed.ordinal, frozenset(words), parsed.house, parsed.corpus)


def compose_registration(canonical: str, flats: list[str], rooms: list[str]) -> str:
    extra = []
    if flats:
        extra.append("кв. " + ", ".join(_flat_token(item) for item in flats))
    if rooms:
        extra.append("ком. " + ", ".join(rooms))
    if not extra:
        return canonical[:500]
    insert = ", " + ", ".join(extra)
    tail = OKRUG_TAIL_RE.search(canonical)
    if tail:
        return (canonical[: tail.start()] + insert + canonical[tail.start() :])[:500]
    return (canonical + insert)[:500]


def choose_house(candidates: list[HouseHit], district_hint: str) -> HouseHit | None:
    if not candidates:
        return None
    if district_hint:
        hinted = [item for item in candidates if item.district == district_hint]
        if not hinted:
            return None
        return max(hinted, key=lambda item: (item.premises, -item.id))
    districts = {item.district for item in candidates if item.district}
    if len(districts) == 1:
        with_district = [item for item in candidates if item.district]
        return max(with_district, key=lambda item: (item.premises, -item.id))
    if len(candidates) == 1:
        return candidates[0]
    return None


def normalize_registration(value: str, index: dict[tuple, list[HouseHit]]) -> str:
    raw = " ".join(str(value or "").split())
    if not raw:
        return ""
    unglued = " ".join(CITY_GLUE_RE.sub(r"\1 ", raw, count=1).split())
    if unglued != raw:
        street, flats, rooms, hint = split_registration(unglued)
        hit = choose_house(index.get(address_fingerprint(street), []), hint) if street else None
        if hit is not None:
            return compose_registration(hit.address, flats, rooms)
    street, flats, rooms, hint = split_registration(raw)
    if not street:
        return compose_registration("", flats, rooms).strip(" ,")[:500]
    hit = choose_house(index.get(address_fingerprint(street), []), hint)
    if hit is not None:
        return compose_registration(hit.address, flats, rooms)
    parsed = parse_house_address(street)
    parsed.name = _identity_name(parsed.name)
    if parsed.type_code and parsed.name and parsed.house:
        return compose_registration(parsed.display(), flats, rooms)
    return compose_registration(_title_loose(street), flats, rooms)


def normalize_premise_number(value: str) -> str:
    text = " ".join(str(value or "").split())
    room = re.fullmatch(r"комн\.?\s*(.+)", text, flags=re.I)
    if room:
        rest = re.sub(r"\s*,\s*", ", ", room.group(1).strip())
        return f"комн. {rest}"[:32]
    letter = re.fullmatch(r"(\d+)([а-яa-z])", text, flags=re.I)
    if letter:
        return letter.group(1) + letter.group(2).upper()
    return text[:32]


def normalize_snils(value: str) -> str:
    raw = str(value or "").strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) != 11:
        return raw
    formatted = f"{digits[0:3]}-{digits[3:6]}-{digits[6:9]} {digits[9:11]}"
    return formatted


def collapse_text(value: str) -> str:
    if not value:
        return value or ""
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    cleaned = []
    blank = False
    for line in lines:
        if not line:
            if not blank:
                cleaned.append("")
            blank = True
            continue
        cleaned.append(line)
        blank = False
    return "\n".join(cleaned).strip()


def normalize_loaded_data(*, apply: bool = True) -> dict[str, int]:
    from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise
    from delayu.services.uzhv_entity_check import repair_linked_entities

    stats = Counter()
    if apply:
        with transaction.atomic():
            _normalize(stats, apply=True, building_model=MunicipalBuilding, premise_model=MunicipalPremise)
            _people_and_text(stats, apply=True)
            repair = repair_linked_entities()
            stats["members_removed_after_names"] = repair["removed_members"]
    else:
        _normalize(stats, apply=False, building_model=MunicipalBuilding, premise_model=MunicipalPremise)
        _people_and_text(stats, apply=False)
    return dict(stats)


def _normalize(stats, *, apply: bool, building_model, premise_model) -> None:
    stats["buildings_unglued"] = _unglue_city(building_model, apply=apply)
    stats["buildings_merged"] = _merge_single_district(building_model, apply=apply)
    stats["buildings_scrubbed"] = _scrub_stray_house_mark(building_model, apply=apply)
    stats["buildings_rewritten"] = _rewrite_stable_display(building_model, apply=apply)
    index = _house_index(building_model)
    stats["citizens_renamed"], stats["citizen_addresses"], stats["citizen_snils"] = _citizens(
        index, apply=apply
    )
    stats["premise_numbers"] = _premise_numbers(premise_model, apply=apply)


def _people_and_text(stats, *, apply: bool) -> None:
    from delayu.models_uzhv import (
        HousingAppeal,
        HousingContract,
        HousingCourtCase,
        HousingEnforcementProceeding,
        HousingHouseholdMember,
        HousingInspectionOrder,
        HousingPersonalAccount,
        HousingPersonalAccountMember,
        MunicipalBuilding,
        PrivateManagedPremise,
        YoungFamilyRecord,
    )

    index = _house_index(MunicipalBuilding)
    stats["members_renamed"] = _rename_field(
        HousingPersonalAccountMember, "full_name", apply=apply, person=True
    )
    stats["household_renamed"] = _rename_field(
        HousingHouseholdMember, "full_name", apply=apply, person=True
    )
    stats["household_addresses"] = _rewrite_address_field(
        HousingHouseholdMember, "reg_address", index, apply=apply
    )
    stats["spouse_renamed"] = _rename_spouse(YoungFamilyRecord, apply=apply)
    stats["appeals"] = _rewrite_appeal_subjects(HousingAppeal, index, apply=apply)
    stats["private_addresses"] = _rewrite_address_field(
        PrivateManagedPremise, "address", index, apply=apply
    )
    stats["private_owners"] = _rename_field(
        PrivateManagedPremise, "owner_name", apply=apply, person=True
    )
    stats["order_addresses"] = _rewrite_address_field(
        HousingInspectionOrder, "check_address", index, apply=apply
    )
    stats["court_addresses"] = _rewrite_address_field(
        HousingCourtCase, "check_address", index, apply=apply
    )
    stats["enforcement_addresses"] = _rewrite_address_field(
        HousingEnforcementProceeding, "check_address", index, apply=apply
    )
    stats["notes"] = 0
    for model, field in (
        (HousingContract, "notes"),
        (HousingContract, "termination_reason"),
        (HousingAppeal, "body"),
        (HousingAppeal, "answer_text"),
        (HousingPersonalAccount, "notes"),
        (MunicipalBuilding, "notes"),
    ):
        stats["notes"] += _collapse_field(model, field, apply=apply)


def _person_token(word: str) -> str:
    if word in {"—", "-"}:
        return word
    if INITIALS_RE.fullmatch(word):
        return "".join(char.upper() if char.isalpha() else char for char in word)
    glued = GLUED_INITIALS_RE.fullmatch(word)
    if glued:
        initials = "".join(char.upper() if char.isalpha() else char for char in glued.group(1))
        return f"{initials} {_title_hyphenated(glued.group(2))}"
    return _title_hyphenated(word)


def _title_hyphenated(word: str) -> str:
    trailing = word.endswith("-") and not word.endswith("--")
    pieces = [piece for piece in word.split("-") if piece]
    titled = "-".join(_title_piece(piece) for piece in pieces)
    if trailing:
        titled += "-"
    return titled


def _identity_name(name: str) -> str:
    """Убирает «д.» и «г. Краснодар», если они прилипли к названию улицы."""
    words = [word for word in (name or "").split() if word != "д"]
    if len(words) >= 3 and words[0] == "г" and words[1] == "краснодар":
        words = words[2:]
    return " ".join(words)


def _title_piece(piece: str) -> str:
    if INITIALS_RE.fullmatch(piece):
        return "".join(char.upper() if char.isalpha() else char for char in piece)
    lower = piece.casefold()
    if not lower:
        return piece
    return lower[:1].upper() + lower[1:]


def _flat_token(value: str) -> str:
    text = value.strip().casefold()
    if text and text[-1].isalpha():
        return text[:-1] + text[-1].upper()
    return text


def _title_loose(value: str) -> str:
    text = " ".join(value.split())
    text = re.sub(
        r"\b(ул|пер|пр|пр-т|бул|пл|мкр|д|корп|кор)\.\s*",
        lambda match: match.group(1).lower() + ". ",
        text,
        flags=re.I,
    )
    text = re.sub(r"\s+,", ",", " ".join(text.split())).strip(" ,")
    words = []
    for word in text.split():
        comma = word.endswith(",")
        core = word[:-1] if comma else word
        bare = core.strip(".").casefold()
        if bare in LOOSE_ABBREV or re.fullmatch(r"\d+(?:/\d+)?[а-яa-z]?", bare):
            words.append(core.lower() + ("," if comma else ""))
            continue
        if len(bare) <= 2 and bare.endswith("."):
            words.append(word)
            continue
        titled = core[:1].upper() + core[1:].lower() if core[:1].isalpha() else core
        words.append(titled + ("," if comma else ""))
    return " ".join(words)


def _house_index(building_model) -> dict[tuple, list[HouseHit]]:
    from delayu.models_uzhv import MunicipalPremise

    counts = {
        row["building_id"]: row["n"]
        for row in MunicipalPremise.objects.values("building_id").annotate(n=Count("id"))
    }
    index: dict[tuple, list[HouseHit]] = defaultdict(list)
    for building in building_model.objects.all().only("id", "address"):
        parsed = parse_house_address(building.address)
        hit = HouseHit(
            id=building.pk,
            address=building.address,
            district=parsed.district,
            premises=counts.get(building.pk, 0),
        )
        index[address_fingerprint(building.address)].append(hit)
    return index


def _unglue_city(building_model, *, apply: bool) -> int:
    changed = 0
    for building in building_model.objects.filter(address__startswith="ул. Г Краснодар"):
        rewritten = CITY_GLUE_RE.sub(r"\1 ", building.address, count=1)
        rewritten = " ".join(rewritten.split())
        if rewritten == building.address:
            continue
        new_key = parse_house_address(rewritten).key
        clash = building_model.objects.filter(
            subsystem_id=building.subsystem_id, address_key=new_key
        ).exclude(pk=building.pk)
        if clash.exists():
            continue
        changed += 1
        if apply:
            building_model.objects.filter(pk=building.pk).update(
                address=rewritten[:500], address_key=new_key
            )
    return changed


def _rewrite_stable_display(building_model, *, apply: bool) -> int:
    changed = 0
    pending = []
    for building in building_model.objects.all().only("id", "address", "address_key"):
        shown = parse_house_address(building.address).display()
        if shown == building.address:
            continue
        if parse_house_address(shown).key != building.address_key:
            continue
        changed += 1
        if apply:
            building.address = shown
            pending.append(building)
    if apply and pending:
        building_model.objects.bulk_update(pending, ["address"], batch_size=500)
    return changed


def _merge_single_district(building_model, *, apply: bool) -> int:
    from delayu.models_uzhv import (
        HousingContract,
        HousingInspection,
        HousingInspectionOrder,
        HousingPersonalAccount,
        HousingPersonalAccountMember,
        MunicipalPremise,
    )

    grouped = defaultdict(list)
    for building in building_model.objects.all():
        parsed = parse_house_address(building.address)
        if not parsed.name or not parsed.house:
            continue
        grouped[
            (
                building.subsystem_id,
                parsed.type_code,
                parsed.ordinal,
                _identity_name(parsed.name),
                parsed.house,
                parsed.corpus,
            )
        ].append((building, parsed.district))
    removed = 0
    for group in grouped.values():
        districts = {district for _, district in group if district}
        if len(districts) != 1:
            continue
        with_district = [building for building, district in group if district]
        without = [building for building, district in group if not district]
        if not with_district or not without:
            continue
        keeper = max(with_district, key=lambda building: (building.premises.count(), -building.pk))
        for other in without:
            removed += 1
            if not apply:
                continue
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
            building_model.objects.filter(pk=keeper.pk).update(
                condition=keeper.condition,
                in_resettlement_program=keeper.in_resettlement_program,
                in_reconstruction_zone=keeper.in_reconstruction_zone,
                reconstruction_program=keeper.reconstruction_program,
                reconstruction_since=keeper.reconstruction_since,
                notes=keeper.notes,
                cadastral_number=keeper.cadastral_number,
                floors=keeper.floors,
                year_built=keeper.year_built,
                total_area_sqm=keeper.total_area_sqm,
                residents_count=keeper.residents_count,
                latitude=keeper.latitude,
                longitude=keeper.longitude,
            )
    return removed


def _scrub_stray_house_mark(building_model, *, apply: bool) -> int:
    changed = 0
    for building in building_model.objects.all():
        parsed = parse_house_address(building.address)
        cleaned = _identity_name(parsed.name)
        if not cleaned or cleaned == parsed.name:
            continue
        parsed.name = cleaned
        shown = parsed.display()
        new_key = parse_house_address(shown).key
        if new_key != building.address_key and building_model.objects.filter(
            subsystem_id=building.subsystem_id, address_key=new_key
        ).exclude(pk=building.pk).exists():
            continue
        if shown == building.address and new_key == building.address_key:
            continue
        changed += 1
        if apply:
            building_model.objects.filter(pk=building.pk).update(address=shown[:500], address_key=new_key)
    return changed


def _citizens(index, *, apply: bool) -> tuple[int, int, int]:
    from delayu.models_uzhv import HousingCitizen

    renamed = addresses = snils = 0
    pending = []
    for citizen in HousingCitizen.objects.all().iterator(chunk_size=2000):
        last_name = normalize_person_name(citizen.last_name)
        first_name = normalize_person_name(citizen.first_name)
        middle_name = normalize_person_name(citizen.middle_name)
        reg_address = normalize_registration(citizen.reg_address, index)
        new_snils = normalize_snils(citizen.snils)
        row_changed = False
        if last_name != citizen.last_name or first_name != citizen.first_name or middle_name != citizen.middle_name:
            renamed += 1
            citizen.last_name = last_name
            citizen.first_name = first_name
            citizen.middle_name = middle_name
            row_changed = True
        if reg_address != citizen.reg_address:
            addresses += 1
            citizen.reg_address = reg_address
            row_changed = True
        if new_snils != citizen.snils:
            snils += 1
            citizen.snils = new_snils
            row_changed = True
        if row_changed and apply:
            pending.append(citizen)
            if len(pending) >= 1000:
                HousingCitizen.objects.bulk_update(
                    pending,
                    ["last_name", "first_name", "middle_name", "reg_address", "snils"],
                    batch_size=1000,
                )
                pending.clear()
    if apply and pending:
        HousingCitizen.objects.bulk_update(
            pending,
            ["last_name", "first_name", "middle_name", "reg_address", "snils"],
            batch_size=1000,
        )
    return renamed, addresses, snils


def _premise_numbers(premise_model, *, apply: bool) -> int:
    grouped = defaultdict(list)
    for premise in premise_model.objects.all().only("id", "building_id", "number"):
        grouped[premise.building_id].append(premise)
    pending = []
    for group in grouped.values():
        current = {premise.number: premise for premise in group}
        planned = {premise.pk: normalize_premise_number(premise.number) for premise in group}
        targets = Counter(planned.values())
        for premise in group:
            new = planned[premise.pk]
            if new == premise.number:
                continue
            if targets[new] > 1:
                continue
            occupant = current.get(new)
            if occupant is not None and occupant.pk != premise.pk and planned[occupant.pk] == occupant.number:
                continue
            premise.number = new
            pending.append(premise)
    if apply and pending:
        premise_model.objects.bulk_update(pending, ["number"], batch_size=500)
    return len(pending)


def _rename_field(model, field: str, *, apply: bool, person: bool) -> int:
    pending = []
    changed = 0
    for row in model.objects.all().iterator(chunk_size=2000):
        current = getattr(row, field) or ""
        new = normalize_person_name(current) if person else collapse_text(current)
        if new == current:
            continue
        changed += 1
        if apply:
            setattr(row, field, new)
            pending.append(row)
            if len(pending) >= 1000:
                model.objects.bulk_update(pending, [field], batch_size=1000)
                pending.clear()
    if apply and pending:
        model.objects.bulk_update(pending, [field], batch_size=1000)
    return changed


def _rewrite_address_field(model, field: str, index, *, apply: bool) -> int:
    pending = []
    changed = 0
    for row in model.objects.all().iterator(chunk_size=500):
        current = getattr(row, field) or ""
        if not current.strip():
            continue
        new = normalize_registration(current, index)
        if new == current:
            continue
        changed += 1
        if apply:
            setattr(row, field, new)
            pending.append(row)
    if apply and pending:
        model.objects.bulk_update(pending, [field], batch_size=500)
    return changed


def _rename_spouse(model, *, apply: bool) -> int:
    pending = []
    changed = 0
    fields = ("spouse_last_name", "spouse_first_name", "spouse_middle_name")
    for row in model.objects.all():
        values = [normalize_person_name(getattr(row, field)) for field in fields]
        if values == [getattr(row, field) for field in fields]:
            continue
        changed += 1
        if apply:
            for field, value in zip(fields, values):
                setattr(row, field, value)
            pending.append(row)
    if apply and pending:
        model.objects.bulk_update(pending, list(fields))
    return changed


def _rewrite_appeal_subjects(model, index, *, apply: bool) -> int:
    pending = []
    changed = 0
    for appeal in model.objects.all().only("id", "subject"):
        subject = appeal.subject or ""
        if ":" in subject:
            head, tail = subject.split(":", 1)
            new = f"{head.strip()}: {normalize_registration(tail.strip(), index)}"[:500]
        else:
            new = collapse_text(subject)[:500]
        if new == subject:
            continue
        changed += 1
        if apply:
            appeal.subject = new
            pending.append(appeal)
    if apply and pending:
        model.objects.bulk_update(pending, ["subject"], batch_size=200)
    return changed


def _collapse_field(model, field: str, *, apply: bool) -> int:
    pending = []
    changed = 0
    dirty = model.objects.filter(
        Q(**{f"{field}__contains": "  "})
        | Q(**{f"{field}__contains": "\r"})
        | Q(**{f"{field}__contains": "\t"})
    )
    for row in dirty.iterator(chunk_size=500):
        current = getattr(row, field) or ""
        new = collapse_text(current)
        if new == current:
            continue
        changed += 1
        if apply:
            setattr(row, field, new)
            pending.append(row)
            if len(pending) >= 500:
                model.objects.bulk_update(pending, [field], batch_size=500)
                pending.clear()
    if apply and pending:
        model.objects.bulk_update(pending, [field], batch_size=500)
    return changed

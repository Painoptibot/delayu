"""Реестр муниципального жилья по округам Краснодара (xlsx от 20.10.2026)."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl
from django.db import transaction

from delayu.models_uzhv import (
    HousingOkrugRegisterChange,
    HousingOkrugRegisterRow,
    HousingOkrugRegisterSnapshot,
    HousingPersonalAccount,
    HousingPersonalAccountMember,
    MunicipalBuilding,
    MunicipalPremise,
)
from delayu.services.uzhv_address import TYPE_LABEL, parse_house_address
from delayu.services.uzhv_normalize import _identity_name, address_fingerprint, normalize_premise_number

MARKER = "Источник: реестр округов 18.12.2026"
SOURCE_DATE = "18.12.2026"
_READY = False
DISTRICT_BY_TOKEN = (
    ("запад", "западный"),
    ("централ", "центральный"),
    ("прикубан", "прикубанский"),
    ("карасун", "карасунский"),
)
DISTRICT_TITLE = {
    "западный": "Западный",
    "центральный": "Центральный",
    "прикубанский": "Прикубанский",
    "карасунский": "Карасунский",
}
PERSON_STOP = (
    "нет",
    "сауми",
    "амо",
    "включен",
    "исключен",
    "право",
    "договор",
    "выписка",
    "письмо",
    "ордер",
    "жалоб",
)


def clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def ensure_okrug_register_storage() -> None:
    global _READY
    if _READY:
        return
    from django.db import connection

    table = HousingOkrugRegisterRow._meta.db_table
    tables = set(connection.introspection.table_names())
    if table not in tables:
        with connection.schema_editor() as editor:
            editor.create_model(HousingOkrugRegisterRow)
        tables.add(table)
    history = HousingOkrugRegisterChange._meta.db_table
    if history not in tables:
        with connection.schema_editor() as editor:
            editor.create_model(HousingOkrugRegisterChange)
        tables.add(history)
    snapshot = HousingOkrugRegisterSnapshot._meta.db_table
    if snapshot not in tables:
        with connection.schema_editor() as editor:
            editor.create_model(HousingOkrugRegisterSnapshot)
    _READY = True


def district_from_name(name: str) -> str:
    low = name.casefold().replace("ё", "е")
    for token, code in DISTRICT_BY_TOKEN:
        if token in low:
            return code
    return ""


def map_header(row) -> dict[str, int]:
    roles: dict[str, int] = {}
    for index, raw in enumerate(row):
        cell = clean(raw).casefold().replace("ё", "е")
        if not cell:
            continue
        if "улиц" in cell and "street" not in roles:
            roles["street"] = index
        elif ("№ дома" in cell or cell == "дом") and "house" not in roles:
            roles["house"] = index
        elif "литер" in cell and "liter" not in roles:
            roles["liter"] = index
        elif "назначен" in cell and "purpose" not in roles:
            roles["purpose"] = index
        elif "квартир" in cell and "площад" not in cell and "flat" not in roles:
            roles["flat"] = index
        elif "данные ук" in cell and "uk_data" not in roles:
            roles["uk_data"] = index
        elif "площад" in cell and "area" not in roles:
            roles["area"] = index
        elif ("наименование ук" in cell or "ук, тсж" in cell or cell.startswith("ук")) and "uk" not in roles:
            roles["uk"] = index
        elif cell.startswith("фио") and "fio" not in roles:
            roles["fio"] = index
        elif ("к-во" in cell or "кол-во" in cell or "количеств" in cell) and "count" not in roles:
            roles["count"] = index
        elif "приватизац" in cell and "privat" not in roles:
            roles["privat"] = index
        elif "исключен" in cell and "exclude" not in roles:
            roles["exclude"] = index
        elif "зарегистрирован" in cell and "rights" not in roles:
            roles["rights"] = index
        elif "служеб" in cell and "order" not in roles:
            roles["order"] = index
        elif ("авар" in cell or "непригод" in cell) and "emergency" not in roles:
            roles["emergency"] = index
        elif ("юстиц" in cell or "бти" in cell) and "justice" not in roles:
            roles["justice"] = index
    if "fio" not in roles and "uk" in roles:
        roles["fio"] = roles["uk"] + 1
    if "count" not in roles and "fio" in roles:
        roles["count"] = roles["fio"] + 1
    if "privat" in roles:
        roles.setdefault("privat_number", roles["privat"] + 1)
        roles.setdefault("privat_date", roles["privat"] + 2)
    if "exclude" in roles:
        roles.setdefault("exclude_extra", roles["exclude"] + 1)
    if "rights" in roles:
        roles.setdefault("rights_extra", roles["rights"] + 1)
    return roles


def _cell(row, roles, name) -> str:
    index = roles.get(name)
    if index is None or index >= len(row):
        return ""
    return clean(row[index])


def short_liter(value: str) -> str:
    text = clean(value)
    if re.fullmatch(r"[0-9A-Za-zА-Яа-яЁё]{1,4}(?:\s*,\s*[0-9A-Za-zА-Яа-яЁё]{1,4})*", text):
        return text
    return ""


def compose_address(street: str, house: str, liter: str, district: str) -> str:
    street_text = clean(street).strip(" ,")
    house_text = clean(house).strip(" ,")
    liter_text = short_liter(liter)
    if not street_text or not house_text:
        return ""
    if re.search(r"\bд\.?\s*\d", street_text, flags=re.I):
        body = street_text
    else:
        body = f"{street_text}, д. {house_text}"
    if liter_text and "литер" not in body.casefold():
        body += f" литер {liter_text}"
    title = DISTRICT_TITLE.get(district, "")
    if title and title.casefold() not in body.casefold():
        body += f", {title} округ"
    parsed = parse_house_address(body)
    parsed.district = district
    if not parsed.name or not parsed.house:
        return ""
    return parsed.display()


def parse_area(value: str):
    text = clean(value).replace(",", ".").replace(" ", "")
    if not text or not re.search(r"\d", text):
        return None
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        number = Decimal(match.group(0))
    except InvalidOperation:
        return None
    if number <= 0 or number > Decimal("2000"):
        return None
    return number.quantize(Decimal("0.01"))


def person_names(value: str) -> list[str]:
    names = []
    for part in re.split(r"[,;]", clean(value)):
        text = " ".join(part.split())
        low = text.casefold().replace("ё", "е")
        if len(text) < 5 or not re.search(r"[а-яё]", text, flags=re.I):
            continue
        if len(re.findall(r"\d", text)) > 2:
            continue
        words = low.split()
        first = words[0] if words else ""
        if first in PERSON_STOP or any(word in PERSON_STOP for word in words):
            continue
        names.append(text[:255])
        if len(names) >= 6:
            break
    return names


def resident_count(value: str) -> int | None:
    match = re.fullmatch(r"\d{1,2}", clean(value))
    if not match:
        return None
    number = int(match.group(0))
    if number <= 0 or number > 30:
        return None
    return number


def is_unfit(value: str) -> bool:
    low = clean(value).casefold()
    if low in {"1", "да", "+"}:
        return True
    return "авар" in low or "непригод" in low or "рассел" in low


def note_block(headers, row, district: str) -> str:
    lines = [f"{MARKER}, {DISTRICT_TITLE.get(district, district)} округ"]
    last = ""
    for index, raw in enumerate(row):
        header = clean(headers[index]) if index < len(headers) else ""
        if header:
            last = header
        value = clean(raw)
        if not value or header.casefold().startswith("улиц") or header in {"№ дома", "дом"}:
            continue
        label = header or last or "сведение"
        if not label:
            continue
        lines.append(f"{label}: {value}"[:500])
    return "\n".join(lines)[:8000]


def iter_sheet_records(path: Path, district: str):
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            yield from _sheet_records(sheet, district)
    finally:
        workbook.close()


def _sheet_records(sheet, district: str):
    if "обход" in sheet.title.casefold():
        return
    header = None
    roles = {}
    street = house = liter = ""
    year_mode = False
    headerless = False
    seen = 0
    for raw in sheet.iter_rows(values_only=True):
        row = list(raw)
        seen += 1
        if header is None:
            if seen > 5:
                return
            found = map_header(row)
            if "street" in found and ("flat" in found or "house" in found):
                header = [clean(item) for item in row]
                roles = found
                year_mode = any("год постройки" in clean(item).casefold() for item in row)
                continue
            if seen == 1 and _headerless_house_row(row) and (sheet.max_row or 0) <= 80:
                header = []
                roles = {"street": 0, "house": 1, "purpose": 2, "flat": 3, "area": 4}
                headerless = True
            else:
                continue
        if headerless and seen > 80:
            return
        if year_mode:
            built = _year_built_row(row, roles, district)
            if built:
                yield built
            continue
        current_street = _cell(row, roles, "street")
        current_house = _cell(row, roles, "house")
        current_liter = _cell(row, roles, "liter")
        if current_street:
            street = current_street
            if current_house:
                house = current_house
        elif current_house:
            house = current_house
        if current_liter:
            liter = current_liter
        flat = normalize_premise_number(_cell(row, roles, "flat"))
        if not street or not house or not flat or flat.casefold() in {"№ квартиры", "квартира"}:
            continue
        address = compose_address(street, house, liter or current_liter, district)
        if not address:
            continue
        area_text = _cell(row, roles, "area")
        yield {
            "address": address,
            "district": district,
            "street": street,
            "house": house,
            "liter": liter or current_liter,
            "flat": flat[:32],
            "area": parse_area(area_text),
            "area_text": area_text,
            "purpose": _cell(row, roles, "purpose"),
            "uk_data": _cell(row, roles, "uk_data"),
            "uk_name": _cell(row, roles, "uk"),
            "residents": _cell(row, roles, "fio"),
            "resident_count_text": _cell(row, roles, "count"),
            "privat_names": _cell(row, roles, "privat"),
            "privat_number": _cell(row, roles, "privat_number"),
            "privat_date": _cell(row, roles, "privat_date"),
            "exclude_info": _cell(row, roles, "exclude"),
            "exclude_extra": _cell(row, roles, "exclude_extra"),
            "rights_info": _cell(row, roles, "rights"),
            "rights_extra": _cell(row, roles, "rights_extra"),
            "service_order": _cell(row, roles, "order"),
            "emergency": _cell(row, roles, "emergency"),
            "justice_request": _cell(row, roles, "justice"),
            "people": person_names(_cell(row, roles, "fio")),
            "count": resident_count(_cell(row, roles, "count")),
            "unfit": is_unfit(_cell(row, roles, "emergency")),
            "year": None,
            "notes": note_block(header, row, district),
        }


def _headerless_house_row(row) -> bool:
    if len(row) < 4:
        return False
    street = clean(row[0])
    house = clean(row[1])
    flat = clean(row[3] if len(row) > 3 else "")
    if not street or not house or not flat:
        return False
    if "улиц" in street.casefold():
        return False
    return bool(re.search(r"\d", house) and re.search(r"\d", flat))


def _year_built_row(row, roles, district: str):
    street = _cell(row, roles, "street")
    house = _cell(row, roles, "house")
    year_text = ""
    for item in row:
        text = clean(item)
        if re.fullmatch(r"19\d{2}|20\d{2}", text):
            year_text = text
    if not street or not house or not year_text:
        return None
    address = compose_address(street, house, "", district)
    if not address:
        return None
    return {"address": address, "year": int(year_text), "flat": "", "notes": ""}


def loose_key(address: str):
    """Дом без учёта «ул.» / «пр.»: так сходятся разные написания одной улицы."""
    parsed = parse_house_address(address)
    if not parsed.name or not parsed.house or not parsed.district:
        return None
    words = frozenset(_identity_name(parsed.name).split())
    if not words:
        return None
    return (parsed.ordinal, words, parsed.house, parsed.corpus, parsed.district)


def merge_same_houses(subsystem, *, fresh_after) -> dict[str, int]:
    """Переносит помещения свежесозданных домов в уже известный дом того же адреса."""
    groups: dict[tuple, list] = {}
    for building in MunicipalBuilding.objects.filter(subsystem=subsystem):
        key = loose_key(building.address)
        if key:
            groups.setdefault(key, []).append(building)
    stats = {"merged_buildings": 0, "moved_premises": 0, "folded_premises": 0}
    for items in groups.values():
        fresh = [item for item in items if item.created_at >= fresh_after]
        older = [item for item in items if item.created_at < fresh_after]
        if len(fresh) != 1 or len(older) != 1:
            continue
        source, target = fresh[0], older[0]
        with transaction.atomic():
            for premise in list(source.premises.all()):
                existing = target.premises.filter(number=premise.number).first()
                if existing is None:
                    premise.building = target
                    premise.save(update_fields=["building"])
                    stats["moved_premises"] += 1
                    continue
                _fold_premise(existing, premise)
                stats["folded_premises"] += 1
            if not source.premises.exists():
                source.delete()
                stats["merged_buildings"] += 1
    return stats


def _fold_premise(existing, incoming):
    changed = []
    if existing.area_sqm is None and incoming.area_sqm is not None:
        existing.area_sqm = incoming.area_sqm
        changed.append("area_sqm")
    if incoming.status == MunicipalPremise.Status.OCCUPIED and existing.status == MunicipalPremise.Status.FREE:
        existing.status = MunicipalPremise.Status.OCCUPIED
        changed.append("status")
    if incoming.unfit_for_living and not existing.unfit_for_living:
        existing.unfit_for_living = True
        existing.usable_for_purpose = False
        changed.extend(["unfit_for_living", "usable_for_purpose"])
    if changed:
        existing.save(update_fields=changed)
    new_account = HousingPersonalAccount.objects.filter(premise=incoming).first()
    old_account = HousingPersonalAccount.objects.filter(premise=existing).first()
    if new_account and old_account is None:
        new_account.premise = existing
        new_account.save(update_fields=["premise"])
    elif new_account and old_account is not None:
        if MARKER not in (old_account.notes or ""):
            old_account.notes = ((old_account.notes or "").rstrip() + "\n\n" + new_account.notes).strip()[:8000]
            old_account.save(update_fields=["notes", "updated_at"])
        known = set(old_account.members.values_list("full_name", flat=True))
        for member in new_account.members.all():
            if member.full_name not in known:
                member.account = old_account
                member.save(update_fields=["account"])
    incoming.delete()


SNAPSHOT_FIELDS = (
    "district",
    "street",
    "house",
    "liter",
    "purpose",
    "flat",
    "area",
    "uk_name",
    "resident_count",
    "privat_number",
    "privat_date",
    "emergency",
    "justice_request",
)


def row_snapshot_payload(row: HousingOkrugRegisterRow) -> dict:
    return {field: getattr(row, field) or "" for field in SNAPSHOT_FIELDS}


def snapshot_okrug_register(subsystem, source_date: str | None = None) -> int:
    ensure_okrug_register_storage()
    rows = HousingOkrugRegisterRow.objects.filter(subsystem=subsystem).order_by()
    if source_date:
        rows = rows.filter(source_date=source_date)
    written = 0
    dates = {}
    fields = ("premise_id", "source_date", "excluded", *SNAPSHOT_FIELDS)
    for row in rows.values(*fields).iterator(chunk_size=500):
        date_key = (row.get("source_date") or "").strip() or "без даты"
        dates.setdefault(date_key, []).append(row)
    for date_key, items in dates.items():
        with transaction.atomic():
            HousingOkrugRegisterSnapshot.objects.filter(subsystem=subsystem, source_date=date_key).delete()
            HousingOkrugRegisterSnapshot.objects.bulk_create(
                [
                    HousingOkrugRegisterSnapshot(
                        subsystem=subsystem,
                        premise_id=row["premise_id"],
                        source_date=date_key,
                        payload={field: row.get(field) or "" for field in SNAPSHOT_FIELDS},
                        excluded=row["excluded"],
                    )
                    for row in items
                ],
                batch_size=500,
            )
        written += len(items)
    return written


def ensure_okrug_snapshots(subsystem) -> list[str]:
    ensure_okrug_register_storage()
    dates = {
        (item or "").strip() or "без даты"
        for item in HousingOkrugRegisterRow.objects.filter(subsystem=subsystem)
        .order_by()
        .values_list("source_date", flat=True)
    }
    known = set(
        HousingOkrugRegisterSnapshot.objects.filter(subsystem=subsystem)
        .order_by()
        .values_list("source_date", flat=True)
    )
    for date_key in dates:
        if date_key not in known:
            snapshot_okrug_register(subsystem, None if date_key == "без даты" else date_key)
    return sorted(
        set(
            HousingOkrugRegisterSnapshot.objects.filter(subsystem=subsystem)
            .order_by()
            .values_list("source_date", flat=True)
        )
    )


def compare_okrug_dates(subsystem, left: str, right: str) -> dict:
    ensure_okrug_snapshots(subsystem)
    left_rows = {
        item.premise_id: item
        for item in HousingOkrugRegisterSnapshot.objects.filter(subsystem=subsystem, source_date=left)
    }
    right_rows = {
        item.premise_id: item
        for item in HousingOkrugRegisterSnapshot.objects.filter(subsystem=subsystem, source_date=right)
    }
    added = []
    excluded = []
    changed = []
    for premise_id, item in right_rows.items():
        previous = left_rows.get(premise_id)
        if previous is None:
            added.append(item)
            continue
        if item.excluded and not previous.excluded:
            excluded.append(item)
            continue
        diffs = []
        for field in SNAPSHOT_FIELDS:
            old = str((previous.payload or {}).get(field) or "")
            new = str((item.payload or {}).get(field) or "")
            if old != new:
                diffs.append({"field": field, "old": old, "new": new})
        if diffs:
            changed.append({"item": item, "diffs": diffs})
    for premise_id, item in left_rows.items():
        if premise_id not in right_rows:
            excluded.append(item)
    return {"added": added, "excluded": excluded, "changed": changed}


def load_okrug_register(subsystem, root: Path) -> dict[str, int]:
    stats = {
        "rows": 0,
        "buildings_created": 0,
        "premises_created": 0,
        "premises_updated": 0,
        "accounts_created": 0,
        "years": 0,
        "skipped": 0,
        "register_rows": 0,
    }
    buildings: dict[str, MunicipalBuilding] = {}
    by_fingerprint: dict[tuple, MunicipalBuilding] = {}
    by_loose: dict[tuple, MunicipalBuilding | None] = {}
    for building in MunicipalBuilding.objects.filter(subsystem=subsystem):
        _remember_building(building, buildings, by_fingerprint, by_loose)
    premise_cache: dict[int, dict[str, MunicipalPremise]] = {}
    ensure_okrug_register_storage()
    snapshot_okrug_register(subsystem)
    files = [path for path in Path(root).rglob("*.xlsx") if not path.name.startswith("~$")]
    for path in files:
        district = district_from_name(path.name) or district_from_name(str(path.parent))
        if not district:
            continue
        ensure_okrug_register_storage()
        batch: list[dict] = []
        for record in iter_sheet_records(path, district):
            record["source_file"] = path.name
            batch.append(record)
            if len(batch) >= 300:
                _apply_batch(subsystem, batch, buildings, by_fingerprint, by_loose, premise_cache, stats)
                batch = []
        if batch:
            _apply_batch(subsystem, batch, buildings, by_fingerprint, by_loose, premise_cache, stats)
    snapshot_okrug_register(subsystem, SOURCE_DATE)
    return stats


def _remember_building(building, buildings, by_fingerprint, by_loose):
    if building.address_key:
        buildings[building.address_key] = building
    parsed = parse_house_address(building.address)
    if parsed.district:
        by_fingerprint[(address_fingerprint(building.address), parsed.district)] = building
    key = loose_key(building.address)
    if not key:
        return
    current = by_loose.get(key, False)
    if current is False:
        by_loose[key] = building
    elif current is not None and current.pk != building.pk:
        by_loose[key] = None


def _apply_batch(subsystem, batch, buildings, by_fingerprint, by_loose, premise_cache, stats):
    with transaction.atomic():
        for record in batch:
            if record.get("year") and not record.get("flat"):
                _apply_year(buildings, record, stats)
                continue
            stats["rows"] += 1
            building = _building(subsystem, buildings, by_fingerprint, by_loose, record["address"], stats)
            if building is None:
                stats["skipped"] += 1
                continue
            _premise(building, premise_cache, record, subsystem, stats)


def _apply_year(buildings, record, stats):
    parsed = parse_house_address(record["address"])
    building = buildings.get(parsed.key)
    if building is None or building.year_built or not record["year"]:
        return
    building.year_built = record["year"]
    building.save(update_fields=["year_built"])
    stats["years"] += 1


def _building(subsystem, buildings, by_fingerprint, by_loose, address, stats):
    parsed = parse_house_address(address)
    if not parsed.name or not parsed.house:
        return None
    found = buildings.get(parsed.key)
    if found is None and parsed.district:
        found = by_fingerprint.get((address_fingerprint(address), parsed.district))
    if found is None:
        found = by_loose.get(loose_key(address))
    if found is not None:
        return found
    building = MunicipalBuilding(subsystem=subsystem, address=parsed.display()[:500])
    building.save()
    _remember_building(building, buildings, by_fingerprint, by_loose)
    stats["buildings_created"] += 1
    return building


def _premise(building, premise_cache, record, subsystem, stats):
    cache = premise_cache.get(building.pk)
    if cache is None:
        cache = {item.number: item for item in building.premises.all()}
        premise_cache[building.pk] = cache
    premise = cache.get(record["flat"])
    occupied = bool(record["people"] or record["count"])
    locked = set()
    if premise is not None:
        existing_row = HousingOkrugRegisterRow.objects.filter(premise=premise).first()
        if existing_row is not None:
            locked = set(existing_row.manual_fields or [])
    if premise is None:
        premise = MunicipalPremise(
            building=building,
            number=record["flat"],
            area_sqm=record["area"],
            status=MunicipalPremise.Status.OCCUPIED if occupied else MunicipalPremise.Status.FREE,
            unfit_for_living=record["unfit"],
            usable_for_purpose=not record["unfit"],
        )
        if record["purpose"] and "сирот" in record["purpose"].casefold():
            premise.specialized_orphan = True
        premise.save()
        cache[premise.number] = premise
        stats["premises_created"] += 1
    else:
        changed = []
        if "area" not in locked and record["area"] is not None and premise.area_sqm != record["area"]:
            premise.area_sqm = record["area"]
            changed.append("area_sqm")
        if occupied and premise.status == MunicipalPremise.Status.FREE:
            premise.status = MunicipalPremise.Status.OCCUPIED
            changed.append("status")
        if "emergency" not in locked and record["unfit"] and not premise.unfit_for_living:
            premise.unfit_for_living = True
            premise.usable_for_purpose = False
            changed.extend(["unfit_for_living", "usable_for_purpose"])
        if changed:
            premise.save(update_fields=changed)
            stats["premises_updated"] += 1
    _account(subsystem, premise, record, stats)
    _register_row(subsystem, premise, record, stats)


def _account(subsystem, premise, record, stats):
    account = HousingPersonalAccount.objects.filter(premise=premise).first()
    if account is None:
        account = HousingPersonalAccount.objects.create(
            subsystem=subsystem,
            premise=premise,
            account_number=f"ДМС-{premise.pk}"[:64],
            notes=record["notes"],
            total_area_sqm=record["area"],
        )
        stats["accounts_created"] += 1
        for name in record["people"]:
            HousingPersonalAccountMember.objects.create(
                account=account,
                full_name=name,
                relation=HousingPersonalAccountMember.Relation.OTHER,
            )
        return
    notes = account.notes or ""
    if "реестр округов" in notes:
        account.notes = record["notes"]
    else:
        account.notes = (notes.rstrip() + "\n\n" + record["notes"]).strip()[:8000]
    if record["area"] is not None:
        account.total_area_sqm = record["area"]
        account.save(update_fields=["notes", "total_area_sqm", "updated_at"])
    else:
        account.save(update_fields=["notes", "updated_at"])
    known = set(account.members.values_list("full_name", flat=True))
    for name in record["people"]:
        if name not in known:
            HousingPersonalAccountMember.objects.create(
                account=account,
                full_name=name,
                relation=HousingPersonalAccountMember.Relation.OTHER,
            )


def _register_row(subsystem, premise, record, stats):
    values = {
        "subsystem": subsystem,
        "district": record.get("district") or "",
        "street": (record.get("street") or "")[:255],
        "house": (record.get("house") or "")[:32],
        "liter": (record.get("liter") or "")[:32],
        "purpose": (record.get("purpose") or "")[:128],
        "flat": (record.get("flat") or "")[:32],
        "area": (record.get("area_text") or "")[:32],
        "uk_data": (record.get("uk_data") or "")[:255],
        "uk_name": (record.get("uk_name") or "")[:255],
        "residents": record.get("residents") or "",
        "resident_count": (record.get("resident_count_text") or "")[:16],
        "privat_names": record.get("privat_names") or "",
        "privat_number": (record.get("privat_number") or "")[:64],
        "privat_date": (record.get("privat_date") or "")[:32],
        "exclude_info": record.get("exclude_info") or "",
        "exclude_extra": record.get("exclude_extra") or "",
        "rights_info": record.get("rights_info") or "",
        "rights_extra": record.get("rights_extra") or "",
        "service_order": record.get("service_order") or "",
        "emergency": (record.get("emergency") or "")[:255],
        "justice_request": (record.get("justice_request") or "")[:255],
        "source_file": (record.get("source_file") or "")[:255],
        "source_date": SOURCE_DATE,
    }
    existing = HousingOkrugRegisterRow.objects.filter(premise=premise).first()
    if existing is None:
        HousingOkrugRegisterRow.objects.create(premise=premise, **values)
    else:
        locked = set(existing.manual_fields or [])
        changed = []
        for field, value in values.items():
            if field in locked:
                current = getattr(existing, field)
                if str(current or "") != str(value or ""):
                    last = (
                        HousingOkrugRegisterChange.objects.filter(
                            row=existing, field=field, kind="import_keep"
                        )
                        .order_by("-id")
                        .first()
                    )
                    if last is None or str(last.new_value or "") != str(value or ""):
                        _record_change(
                            existing,
                            field=field,
                            old_value=current,
                            new_value=value,
                            kind="import_keep",
                        )
                continue
            if getattr(existing, field) != value:
                setattr(existing, field, value)
                changed.append(field)
        if changed:
            existing.save(update_fields=changed + ["updated_at"])
    stats["register_rows"] += 1


FIELD_TITLES = {
    "district": "Округ",
    "street": "Улица",
    "house": "Дом",
    "liter": "Литер",
    "purpose": "Назначение",
    "flat": "Квартира",
    "area": "Площадь",
    "uk_data": "Данные УК",
    "uk_name": "УК, ТСЖ",
    "residents": "ФИО",
    "resident_count": "Кол-во",
    "privat_names": "Приватизация: ФИО",
    "privat_number": "№ договора",
    "privat_date": "Дата",
    "exclude_info": "Исключение из реестра",
    "exclude_extra": "Доп. сведения",
    "rights_info": "Права",
    "rights_extra": "Доп. сведения о правах",
    "service_order": "Служебные ордера",
    "emergency": "Аварийность",
    "justice_request": "Юстиция, БТИ",
    "excluded": "Исключение",
    "premise": "Помещение",
}

REGISTER_EDIT_FIELDS = (
    "district",
    "street",
    "house",
    "liter",
    "purpose",
    "flat",
    "area",
    "uk_data",
    "uk_name",
    "residents",
    "resident_count",
    "privat_names",
    "privat_number",
    "privat_date",
    "exclude_info",
    "exclude_extra",
    "rights_info",
    "rights_extra",
    "service_order",
    "emergency",
    "justice_request",
)


def _actor_name(actor) -> str:
    if actor is None:
        return ""
    return (getattr(actor, "get_username", lambda: "")() or str(actor))[:150]


def _record_change(row, *, field, old_value, new_value, kind="edit", actor=None) -> None:
    HousingOkrugRegisterChange.objects.create(
        row=row,
        field=field,
        old_value="" if old_value is None else str(old_value),
        new_value="" if new_value is None else str(new_value),
        kind=kind,
        actor_id=getattr(actor, "pk", None),
        actor_name=_actor_name(actor),
    )


def _sync_premise_from_row(row: HousingOkrugRegisterRow) -> None:
    premise = row.premise
    flat = row.flat
    if flat:
        taken = (
            MunicipalPremise.objects.filter(building_id=premise.building_id, number=flat)
            .exclude(pk=premise.pk)
            .exists()
        )
        if taken:
            raise ValueError("В этом доме уже есть помещение с таким номером")
    premise_fields = []
    if flat and premise.number != flat:
        premise.number = flat
        premise_fields.append("number")
    area = parse_area(row.area)
    if area is not None and premise.area_sqm != area:
        premise.area_sqm = area
        premise_fields.append("area_sqm")
    if is_unfit(row.emergency) and not premise.unfit_for_living:
        premise.unfit_for_living = True
        premise.usable_for_purpose = False
        premise_fields.extend(["unfit_for_living", "usable_for_purpose"])
    if premise_fields:
        premise.save(update_fields=premise_fields)


def save_okrug_register_edit(row: HousingOkrugRegisterRow, cleaned: dict, actor=None) -> HousingOkrugRegisterRow:
    """Сохраняет строку реестра и переносит номер, площадь и аварийность в помещение."""
    from delayu.services.uzhv_normalize import normalize_premise_number

    locked = list(row.manual_fields or [])
    for field in REGISTER_EDIT_FIELDS:
        value = cleaned.get(field)
        old = getattr(row, field)
        if field == "flat":
            value = normalize_premise_number(value or "")
        else:
            value = "" if value is None else str(value)
        if str(old or "") == str(value or ""):
            continue
        setattr(row, field, value)
        _record_change(row, field=field, old_value=old, new_value=value, actor=actor)
        if field not in locked:
            locked.append(field)
    row.manual_fields = locked
    row.updated_by_id = getattr(actor, "pk", None)
    _sync_premise_from_row(row)
    row.save()
    return row


def patch_okrug_register_cell(row: HousingOkrugRegisterRow, field: str, value: str, actor=None) -> str:
    if field not in REGISTER_EDIT_FIELDS:
        raise ValueError("Это поле в таблице не правится")
    cleaned = {item: getattr(row, item) for item in REGISTER_EDIT_FIELDS}
    cleaned[field] = value
    save_okrug_register_edit(row, cleaned, actor=actor)
    return getattr(row, field) or ""


def exclude_okrug_register_row(row: HousingOkrugRegisterRow, reason: str, actor=None) -> None:
    text = " ".join(str(reason or "").split())[:255]
    if not text:
        raise ValueError("Укажите причину исключения")
    _record_change(row, field="excluded", old_value="нет", new_value=text, kind="exclude", actor=actor)
    row.excluded = True
    row.exclude_reason = text
    row.exclude_info = row.exclude_info or text
    row.updated_by_id = getattr(actor, "pk", None)
    row.save(update_fields=["excluded", "exclude_reason", "exclude_info", "updated_by_id", "updated_at"])


def restore_okrug_register_row(row: HousingOkrugRegisterRow, actor=None) -> None:
    _record_change(row, field="excluded", old_value=row.exclude_reason, new_value="", kind="restore", actor=actor)
    row.excluded = False
    row.exclude_reason = ""
    row.updated_by_id = getattr(actor, "pk", None)
    row.save(update_fields=["excluded", "exclude_reason", "updated_by_id", "updated_at"])


def add_okrug_register_row(subsystem, premise: MunicipalPremise, district: str, actor=None) -> HousingOkrugRegisterRow:
    if HousingOkrugRegisterRow.objects.filter(premise=premise).exists():
        raise ValueError("У этого помещения уже есть строка реестра")
    building = premise.building
    parsed = parse_house_address(building.address)
    street = " ".join(
        part
        for part in (TYPE_LABEL.get(parsed.type_code, ""), parsed.ordinal, parsed.name)
        if part
    )
    if not street:
        street = building.address
    chosen = district if district in DISTRICT_TITLE else (parsed.district or "")
    row = HousingOkrugRegisterRow.objects.create(
        subsystem=subsystem,
        premise=premise,
        district=chosen,
        street=street[:255],
        house=(parsed.house or "")[:32],
        liter=(parsed.liter or "")[:32],
        flat=premise.number,
        area="" if premise.area_sqm is None else str(premise.area_sqm),
        source_file="ручная строка",
        source_date="",
        updated_by_id=getattr(actor, "pk", None),
        manual_fields=["flat", "area"],
    )
    _record_change(row, field="premise", old_value="", new_value=str(premise.pk), kind="add", actor=actor)
    return row


def annotate_okrug_rows(rows) -> None:
    from delayu.models_uzhv import HousingContract, UzhvSaumiLink, UzhvSaumiMatch

    items = list(rows)
    premise_ids = [row.premise_id for row in items]
    building_ids = [row.premise.building_id for row in items]
    saumi_links = {
        link.premise_id: link
        for link in UzhvSaumiLink.objects.filter(kind="premise", premise_id__in=premise_ids or [0])
    }
    queued_premises = set(
        UzhvSaumiMatch.objects.filter(premise_id__in=premise_ids or [0], resolution="").values_list(
            "premise_id", flat=True
        )
    )
    queued_buildings = set(
        UzhvSaumiMatch.objects.filter(building_id__in=building_ids or [0], resolution="").values_list(
            "building_id", flat=True
        )
    )
    premise_set = set(premise_ids)
    building_set = set(building_ids)
    for kind, candidate_ids in UzhvSaumiMatch.objects.filter(resolution="").values_list(
        "kind", "candidate_ids"
    ):
        for item in candidate_ids or []:
            try:
                object_id = int(item)
            except (TypeError, ValueError):
                continue
            if kind == "premise" and object_id in premise_set:
                queued_premises.add(object_id)
            elif kind == "building" and object_id in building_set:
                queued_buildings.add(object_id)
    accounts = {
        account.premise_id: account.pk
        for account in HousingPersonalAccount.objects.filter(premise_id__in=premise_ids or [0])
    }
    contracts = {}
    for contract in HousingContract.objects.filter(premise_id__in=premise_ids or [0]).order_by("-id"):
        contracts.setdefault(contract.premise_id, contract.pk)
    conflict_ids = set(
        HousingOkrugRegisterChange.objects.filter(
            row_id__in=[row.pk for row in items] or [0], kind="import_keep"
        ).values_list("row_id", flat=True)
    )
    dup_keys = set()
    seen = {}
    for row in HousingOkrugRegisterRow.objects.filter(
        premise__building_id__in=building_ids or [0], excluded=False
    ).values("premise__building_id", "flat", "id"):
        key = (row["premise__building_id"], (row["flat"] or "").casefold())
        if key in seen and row["flat"]:
            dup_keys.add(key)
        seen[key] = row["id"]
    for row in items:
        parsed_area = parse_area(row.area)
        link = saumi_links.get(row.premise_id)
        snapshot = (link.snapshot or {}) if link is not None else {}
        saumi_area = parse_area(str(snapshot.get("Площадь, м²") or ""))
        saumi_unfit = str(snapshot.get("Не проживать") or "").strip().casefold() in {
            "да",
            "1",
            "true",
            "не проживать",
        }
        row.saumi_key = link.saumi_key if link is not None else ""
        if row.saumi_key:
            row.saumi_state = "есть"
        elif row.premise_id in queued_premises or row.premise.building_id in queued_buildings:
            row.saumi_state = "очередь"
        else:
            row.saumi_state = "нет"
        row.account_id = accounts.get(row.premise_id)
        row.contract_id = contracts.get(row.premise_id)
        row.import_conflict = row.pk in conflict_ids
        row.number_mismatch = (row.flat or "") != (row.premise.number or "")
        row.area_mismatch = parsed_area is not None and row.premise.area_sqm != parsed_area
        row.unfit_mismatch = is_unfit(row.emergency) != bool(row.premise.unfit_for_living)
        row.saumi_area_mismatch = (
            bool(row.saumi_key) and saumi_area is not None and parsed_area is not None and saumi_area != parsed_area
        )
        row.saumi_unfit_mismatch = bool(row.saumi_key) and saumi_unfit != bool(row.premise.unfit_for_living)
        row.house_emergency = row.premise.building.condition == "emergency"
        row.premise_unfit = row.premise.unfit_for_living
        row.missing_required = not (row.street and row.house and row.flat)
        row.duplicate_flat = (row.premise.building_id, (row.flat or "").casefold()) in dup_keys


def sync_okrug_register_flats() -> int:
    """После нормализации номеров квартир подтягивает тот же номер в строку реестра."""
    changed = 0
    pending = []
    for row in HousingOkrugRegisterRow.objects.select_related('premise').iterator(chunk_size=1000):
        number = row.premise.number or ''
        if row.flat == number or "flat" in (row.manual_fields or []):
            continue
        row.flat = number
        pending.append(row)
        changed += 1
        if len(pending) >= 500:
            HousingOkrugRegisterRow.objects.bulk_update(pending, ['flat'], batch_size=500)
            pending.clear()
    if pending:
        HousingOkrugRegisterRow.objects.bulk_update(pending, ['flat'], batch_size=500)
    return changed

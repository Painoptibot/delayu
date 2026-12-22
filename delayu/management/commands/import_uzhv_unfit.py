"""Перечень непригодных жилых помещений (Excel УЖВ) в контур переселения."""
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import openpyxl
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count

from delayu.models import Subsystem
from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise
from delayu.services.uzhv_address import parse_house_address

MARKER = "Источник: перечень непригодных на 21.10.2026"
OKRUGS = {
    "непр ПВО": "Прикубанский",
    "непр КВО": "Карасунский",
    "непр ЦВО": "Центральный",
    "непр ЗВО": "Западный",
}
MARK_RE = re.compile(
    r"кв\.?|квартир[аы]|пом(?:ещение|ещения)?\.?"
    r"|(?<![А-Яа-яЁё])ком(?:н(?:ат[аы])?\.?|\.|(?=\s+\d))"
    r"|(?<![А-Яа-яЁё])инв\.?\s*№",
    re.I,
)
LOCALITY_RE = re.compile(
    r"\s+(?:в\s+с/т|в\s+пос(?:елке|ёлке|\.)|в\s+п\.|станиц[ае])\s+.+$",
    re.I,
)
PAREN_RE = re.compile(r"\s*\([^)]*\)\s*$")
APT_TOKEN_RE = re.compile(r"^\d+(?:/\d+)?[а-яa-z]?$", re.I)
DATE_TEXT_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")


def clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return " ".join(str(value).split())


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean(value)
    found = DATE_TEXT_RE.match(text)
    if found:
        return date(int(found.group(3)), int(found.group(2)), int(found.group(1)))
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text[:10])
    return None


def decision_ref(value):
    text = clean(value).strip(".")
    if not text:
        return ""
    if re.fullmatch(r"\d+", text):
        return f"Постановление № {text}"[:128]
    if text.lower().startswith("№"):
        return text[:128]
    return f"№ {text}"[:128]


def _peel_locality(text):
    extra = []
    current = text
    paren = PAREN_RE.search(current)
    if paren:
        extra.append(paren.group(0).strip(" ()"))
        current = current[: paren.start()].strip(" ,")
    locality = LOCALITY_RE.search(current)
    if locality:
        extra.append(locality.group(0).strip())
        current = current[: locality.start()].strip(" ,")
    return current, extra


def split_address(address):
    """Дом отдельно, помещения списком. Уточнение адреса не попадает в ключ дома."""
    text, extra = _peel_locality(clean(address))
    marks = list(MARK_RE.finditer(text))
    unit = ""
    kind = ""
    house = text
    if marks:
        apartments = [item for item in marks if item.group(0).lower().startswith(("кв", "кварт"))]
        rooms = [item for item in marks if item.group(0).lower().startswith("ком")]
        others = [item for item in marks if item not in apartments and item not in rooms]
        if apartments or rooms:
            chosen = (apartments or rooms)[-1]
        else:
            chosen = others[0]
        if chosen.group(0).lower().startswith("инв"):
            premise_marks = [
                item
                for item in marks
                if item.start() < chosen.start() and item.group(0).lower().startswith("пом")
            ]
            if premise_marks:
                chosen = premise_marks[0]
        house = text[: chosen.start()].strip(" ,")
        unit = text[chosen.end() :].strip(" .,")
        token = chosen.group(0).lower()
        if token.startswith(("кв", "кварт")):
            kind = "кв"
        elif token.startswith("ком"):
            kind = "ком"
        else:
            kind = "инв" if "инв" in text[chosen.start() : chosen.start() + 24].lower() else "пом"
    house, house_extra = _peel_locality(house)
    unit, unit_extra = _peel_locality(unit)
    extra.extend(house_extra)
    extra.extend(unit_extra)
    house = re.sub(r"\bлит\.", "литер ", house, flags=re.I)
    house = " ".join(house.split()).strip(" ,")
    if kind == "инв":
        unit = re.sub(r"^инв\.?\s*№?\s*", "", unit, flags=re.I).strip()
    unit = re.sub(r"^№\s*", "", unit).strip(" ,")
    return house, _premise_numbers(kind, unit), "; ".join(part for part in extra if part)


def _premise_numbers(kind, unit):
    prefix = {"ком": "ком. ", "инв": "инв. ", "пом": "пом. "}.get(kind, "")
    if not unit:
        return ["дом"]
    parts = [part.strip() for part in unit.split(",") if part.strip()]
    if parts and all(APT_TOKEN_RE.match(part.replace(" ", "")) for part in parts):
        return [f"{prefix}{part.replace(' ', '')}"[:32] for part in parts]
    label = f"{prefix}{unit}".strip()
    return [label[:32] or "дом"]


def reason_for(row, earlier):
    lines = []
    if row["note"]:
        lines.append(f"Примечание: {row['note']}")
    if row["applicant"]:
        lines.append(f"Заявитель: {row['applicant']}")
    if row["ownership"]:
        lines.append(f"Собственность: {row['ownership']}")
    for item in earlier:
        when = item["decision_at"].strftime("%d.%m.%Y") if item["decision_at"] else ""
        bits = [item["decision_ref"], when]
        if item["applicant"]:
            bits.append(item["applicant"])
        lines.append("Ранее: " + ", ".join(bit for bit in bits if bit))
    for item in earlier:
        if item["note"] and item["note"] != row["note"]:
            lines.append(f"Примечание ранее: {item['note']}")
    if row["extra"]:
        lines.append(f"Уточнение адреса: {row['extra']}")
    lines.append(f"Округ: {row['okrug']}")
    lines.append(MARKER)
    return "\n".join(lines)


def parse_rows(path):
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = []
    for name in workbook.sheetnames:
        okrug = OKRUGS.get(name.strip(), "")
        if not okrug:
            continue
        sheet = workbook[name]
        for raw in sheet.iter_rows(values_only=True):
            values = list(raw) + [None] * 7
            address = clean(values[1])
            if not re.search(r"[А-Яа-яЁё]", address) or address.lower() == "адрес":
                continue
            house, numbers, extra = split_address(address)
            rows.append(
                {
                    "address": address,
                    "house": house,
                    "numbers": numbers,
                    "extra": extra,
                    "applicant": clean(values[2]),
                    "ownership": clean(values[3]),
                    "decision_at": as_date(values[4]),
                    "decision_ref": decision_ref(values[5]),
                    "note": clean(values[6]),
                    "okrug": okrug,
                }
            )
    workbook.close()
    return rows


def _identity(parsed):
    return (parsed.ordinal, parsed.name, parsed.house, parsed.corpus)


class Command(BaseCommand):
    help = "Загружает перечень непригодных помещений в жилфонд АИС УЖВ"

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        path = Path(options["path"])
        if not path.is_file():
            raise CommandError(f"Файл не найден: {path}")
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if subsystem is None:
            raise CommandError("Подсистема uzhv не найдена.")
        parsed = parse_rows(path)
        if not parsed:
            raise CommandError("В файле нет строк с адресами.")
        stats = apply_unfit_rows(subsystem, parsed, dry_run=options["dry_run"])
        self.stdout.write(
            self.style.SUCCESS(
                "Непригодные: в файле {file_rows}, помещений {premises}, "
                "домов найдено {matched}, домов создано {created_buildings}, "
                "помещений создано {created_premises}, обновлено {updated_premises}".format(**stats)
            )
        )


def apply_unfit_rows(subsystem, parsed, dry_run=False):
    buildings = list(
        MunicipalBuilding.objects.filter(subsystem=subsystem).annotate(premise_count=Count("premises"))
    )
    by_key = {item.address_key: item for item in buildings if item.address_key}
    by_identity = defaultdict(list)
    for item in buildings:
        parsed_house = parse_house_address(item.address)
        if parsed_house.name and parsed_house.house:
            by_identity[_identity(parsed_house)].append(item)

    grouped = defaultdict(list)
    matched, created_keys = set(), set()
    for row in parsed:
        house = parse_house_address(row["house"])
        building = _find_building(house, row["okrug"], by_key, by_identity)
        if building is None:
            created_keys.add(house.key or row["house"])
            holder = house.key or row["house"]
        else:
            matched.add(building.pk)
            holder = f"id:{building.pk}"
        numbers = list(row["numbers"])
        if numbers == ["дом"] and house.liter:
            numbers = [("лит. " + house.liter)[:32]]
        for number in numbers:
            grouped[(holder, number)].append((row, house, building))

    created_premises = updated_premises = 0
    if dry_run:
        return {
            "file_rows": len(parsed),
            "premises": len(grouped),
            "matched": len(matched),
            "created_buildings": len(created_keys),
            "created_premises": len(grouped),
            "updated_premises": 0,
        }

    with transaction.atomic():
        for (holder, number), items in grouped.items():
            row, house, building = _latest(items)
            earlier = [
                other
                for other, _, _ in items
                if other is not row
            ]
            if building is None:
                building = by_key.get(house.key)
            if building is None:
                building = MunicipalBuilding.objects.create(
                    subsystem=subsystem,
                    address=(row["house"] or house.display())[:500],
                    notes=f"{MARKER}\nОкруг: {row['okrug']}",
                )
                by_key[building.address_key] = building
                if house.key:
                    by_key[house.key] = building
            premise = MunicipalPremise.objects.filter(building=building, number__iexact=number).first()
            reason = reason_for(row, earlier)
            if premise is None:
                MunicipalPremise.objects.create(
                    building=building,
                    number=number[:32],
                    unfit_for_living=True,
                    usable_for_purpose=False,
                    unfit_decision_ref=row["decision_ref"],
                    unfit_decision_at=row["decision_at"],
                    unfit_reason=reason,
                )
                created_premises += 1
                continue
            premise.unfit_for_living = True
            premise.usable_for_purpose = False
            premise.unfit_decision_ref = row["decision_ref"]
            premise.unfit_decision_at = row["decision_at"]
            premise.unfit_reason = reason
            premise.save(
                update_fields=[
                    "unfit_for_living",
                    "usable_for_purpose",
                    "unfit_decision_ref",
                    "unfit_decision_at",
                    "unfit_reason",
                ]
            )
            updated_premises += 1
    return {
        "file_rows": len(parsed),
        "premises": len(grouped),
        "matched": len(matched),
        "created_buildings": len(created_keys),
        "created_premises": created_premises,
        "updated_premises": updated_premises,
    }


def _latest(items):
    def sort_key(item):
        row = item[0]
        return (row["decision_at"] or date.min, row["decision_ref"])

    ordered = sorted(items, key=sort_key)
    return ordered[-1]


def _find_building(house, okrug, by_key, by_identity):
    found = by_key.get(house.key)
    if found is not None or not house.name or not house.house:
        return found
    candidates = by_identity.get(_identity(house), [])
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    named = [item for item in candidates if okrug and okrug.lower() in item.address.lower()]
    if len(named) == 1:
        return named[0]
    return max(candidates, key=lambda item: (item.premise_count, item.pk))

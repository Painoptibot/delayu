"""Перечень аварийных домов (Excel УЖВ) в жилфонд контура."""
import re
from datetime import date, datetime
from pathlib import Path

import openpyxl
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from delayu.models import Subsystem
from delayu.models_uzhv import MunicipalBuilding

MARKER = "Источник: перечень аварийных на 20.10.2026"
DECREE_RE = re.compile(r"от\s+(\d{2}\.\d{2}\.\d{4})\s+№\s*(\d+)")
YEAR_RE = re.compile(r"^(\d{4}) год$")


def clean(value):
    if value is None:
        return ""
    return " ".join(str(value).split())


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def join_address(left, right):
    left_text = clean(left)
    right_text = clean(right)
    if left_text.isdigit():
        left_text = ""
    return f"{left_text} {right_text}".strip(" ,")[:500]


def act_label(kind, number, when):
    kind_text = clean(kind) or "Постановление"
    number_text = clean(number).strip(".")
    found = as_date(when)
    if number_text and found:
        return f"{kind_text} № {number_text} от {found.strftime('%d.%m.%Y')}"[:255]
    if number_text:
        return f"{kind_text} № {number_text}"[:255]
    if found:
        return f"{kind_text} от {found.strftime('%d.%m.%Y')}"[:255]
    return ""


def parse_rows(path):
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook[workbook.sheetnames[0]]
    section = ""
    in_program = False
    section_act = ""
    section_date = None
    year_group = ""
    rows = []
    for raw in sheet.iter_rows(values_only=True):
        values = list(raw) + [None] * 7
        blob = " ".join(clean(item) for item in values if clean(item))
        if blob.startswith("Перечень"):
            section = blob
            year_group = ""
            in_program = (
                "адресной программы" in blob.lower() and "не вошедших" not in blob.lower()
            )
            decree = DECREE_RE.search(blob)
            if decree:
                section_date = datetime.strptime(decree.group(1), "%d.%m.%Y").date()
                section_act = f"Постановление № {decree.group(2)} от {decree.group(1)}"
            else:
                section_date = None
                section_act = ""
            continue
        year_match = YEAR_RE.match(blob)
        if year_match:
            year_group = year_match.group(1)
            continue
        left, right = values[2], values[3]
        address = join_address(left, right)
        if not re.search(r"[А-Яа-яЁё]", address):
            continue
        if address.lower() in {"адрес", "№ п/п"}:
            continue
        own_act = act_label(values[4], values[5], values[6])
        own_date = as_date(values[6])
        rows.append(
            {
                "address": address,
                "in_program": in_program,
                "section": section,
                "year_group": year_group,
                "act": own_act or section_act,
                "act_date": own_date or (section_date if not own_act else None),
            }
        )
    workbook.close()
    return rows


def notes_for(row):
    lines = [MARKER, "Перечень аварийных домов на 20.10.2026"]
    if row["section"]:
        lines.append(row["section"])
    if row["year_group"]:
        lines.append(f"Группа перечня: {row['year_group']} год")
    if row["act"]:
        lines.append(f"Нормативный акт: {row['act']}")
    return "\n".join(lines)


def merge_notes(old, block):
    text = (old or "").strip()
    if MARKER in text:
        head = text.split(MARKER)[0].rstrip()
        return f"{head}\n{block}".strip() if head else block
    if text:
        return f"{text}\n{block}"
    return block


class Command(BaseCommand):
    help = "Загружает перечень аварийных домов в жилфонд АИС УЖВ"

    def add_arguments(self, parser):
        parser.add_argument("path")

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
        created = updated = 0
        with transaction.atomic():
            from delayu.services.uzhv_address import parse_house_address

            existing = {
                item.address_key: item
                for item in MunicipalBuilding.objects.filter(subsystem=subsystem)
                if item.address_key
            }
            for row in parsed:
                house = parse_house_address(row["address"])
                row["address"] = house.display()
                building = existing.get(house.key)
                notes = merge_notes(building.notes if building else "", notes_for(row))
                if building is None:
                    building = MunicipalBuilding.objects.create(
                        subsystem=subsystem,
                        address=row["address"],
                        condition=MunicipalBuilding.Condition.EMERGENCY,
                        in_resettlement_program=row["in_program"],
                        reconstruction_program=(row["act"] or "")[:255],
                        reconstruction_since=row["act_date"],
                        notes=notes,
                    )
                    existing[building.address_key] = building
                    created += 1
                    continue
                building.condition = MunicipalBuilding.Condition.EMERGENCY
                if row["in_program"]:
                    building.in_resettlement_program = True
                building.reconstruction_program = (row["act"] or "")[:255]
                building.reconstruction_since = row["act_date"]
                building.notes = notes
                building.save(
                    update_fields=[
                        "condition",
                        "in_resettlement_program",
                        "reconstruction_program",
                        "reconstruction_since",
                        "notes",
                    ]
                )
                updated += 1
        in_program = sum(1 for row in parsed if row["in_program"])
        self.stdout.write(
            self.style.SUCCESS(
                f"Аварийные дома: в файле {len(parsed)}, создано {created}, "
                f"обновлено {updated}, в программе переселения {in_program}"
            )
        )

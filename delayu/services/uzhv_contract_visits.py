"""Журнал обращений за договором из Excel заказчика."""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import openpyxl
from django.db import transaction

from delayu.models import Subsystem
from delayu.models_uzhv import HousingContractVisit

PHONE_RE = re.compile(r"(?:\+7|8|7)[\s\-(]*\d[\d\s\-()]{8,}\d")
DATE_RE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")


def clean(value, limit=500) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    match = DATE_RE.search(clean(value, 80))
    if not match:
        return None
    try:
        return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
    except ValueError:
        return None


def split_phone(text: str) -> tuple[str, str]:
    found = PHONE_RE.search(text or "")
    if not found:
        return clean(text), ""
    phone = clean(found.group(0), 64)
    address = clean((text[: found.start()] + " " + text[found.end() :]).strip(" ,;"))
    return address, phone


def _cells(row) -> list[str]:
    return [clean(item, 800) for item in row]


def _parse_2024(rows):
    month = ""
    for number, row in rows:
        cells = _cells(row)
        if number == 1 or cells[1:4] == ["№ п/п", "Дата", "Заявитель"]:
            continue
        if cells[0]:
            month = cells[0]
        applicant = cells[3] if len(cells) > 3 else ""
        if not applicant:
            continue
        address, phone = split_phone(cells[4] if len(cells) > 4 else "")
        own_phone = cells[5] if len(cells) > 5 else ""
        yield {
            "kind": HousingContractVisit.Kind.VISIT,
            "visited_on": as_date(row[2] if len(row) > 2 else None),
            "applicant_name": applicant[:255],
            "address": address,
            "phone": clean(own_phone, 64) or phone,
            "result": cells[6] if len(cells) > 6 else "",
            "requisites": cells[7] if len(cells) > 7 else "",
            "executor": cells[8] if len(cells) > 8 else "",
            "notes": " ".join(part for part in (month, cells[9] if len(cells) > 9 else "") if part)[:2000],
            "source_row": number,
        }


def _parse_archive(rows):
    for number, row in rows:
        cells = _cells(row)
        if cells[:2] == ["Дата", "Заявитель"]:
            continue
        applicant = cells[1] if len(cells) > 1 else ""
        if not applicant:
            continue
        address, phone = split_phone(cells[2] if len(cells) > 2 else "")
        yield {
            "kind": HousingContractVisit.Kind.VISIT,
            "visited_on": as_date(row[0] if row else None),
            "applicant_name": applicant[:255],
            "address": address,
            "phone": phone,
            "result": cells[3] if len(cells) > 3 else "",
            "source_row": number,
        }


def _parse_move_in(rows):
    for number, row in rows:
        cells = _cells(row)
        if cells[:1] == ["Дата"] and "Заявитель" in cells:
            continue
        applicant = cells[1] if len(cells) > 1 else ""
        if not applicant:
            continue
        address, phone = split_phone(cells[5] if len(cells) > 5 else "")
        yield {
            "kind": HousingContractVisit.Kind.MOVE_IN,
            "visited_on": as_date(row[0] if row else None),
            "applicant_name": applicant[:255],
            "basis": cells[2] if len(cells) > 2 else "",
            "related_person": cells[3] if len(cells) > 3 else "",
            "notes": cells[4] if len(cells) > 4 else "",
            "address": address,
            "phone": phone,
            "result": cells[6] if len(cells) > 6 else "",
            "source_row": number,
        }


def _parse_decrees_2024(rows):
    month = ""
    for number, row in rows:
        cells = _cells(row)
        if cells[2:3] == ["Наниматель"] or cells[0] == "2024" and not cells[2]:
            continue
        if cells[0]:
            month = cells[0]
        applicant = cells[2] if len(cells) > 2 else ""
        if not applicant:
            continue
        yield {
            "kind": HousingContractVisit.Kind.DECREE,
            "applicant_name": applicant[:255],
            "address": cells[3] if len(cells) > 3 else "",
            "phone": cells[4] if len(cells) > 4 else "",
            "contract_kind": cells[5] if len(cells) > 5 else "",
            "requisites": cells[6] if len(cells) > 6 else "",
            "basis": cells[7] if len(cells) > 7 else "",
            "notes": " ".join(
                part for part in (
                    month,
                    cells[8] if len(cells) > 8 else "",
                    cells[9] if len(cells) > 9 else "",
                ) if part
            )[:2000],
            "source_row": number,
        }


def _parse_commercial(rows):
    for number, row in rows:
        cells = _cells(row)
        if cells[:2] == ["Дата", "Заявитель"]:
            continue
        applicant = cells[1] if len(cells) > 1 else ""
        if not applicant:
            continue
        address, phone = split_phone(cells[2] if len(cells) > 2 else "")
        yield {
            "kind": HousingContractVisit.Kind.COMMERCIAL,
            "visited_on": as_date(row[0] if row else None),
            "applicant_name": applicant[:255],
            "address": address,
            "phone": phone,
            "basis": cells[3] if len(cells) > 3 else "",
            "result": cells[4] if len(cells) > 4 else "",
            "source_row": number,
        }


def _parse_service(rows):
    for number, row in rows:
        cells = _cells(row)
        applicant = cells[1] if len(cells) > 1 else ""
        if not applicant or applicant.lower().startswith("заявитель"):
            continue
        address, phone = split_phone(cells[2] if len(cells) > 2 else "")
        yield {
            "kind": HousingContractVisit.Kind.SERVICE,
            "applicant_name": applicant[:255],
            "address": address,
            "phone": phone,
            "basis": cells[0],
            "result": cells[3] if len(cells) > 3 else "",
            "source_row": number,
        }


def _parse_old_decrees(rows):
    for number, row in rows:
        cells = _cells(row)
        if "постановлен" in cells[0].lower() and "фио" in " ".join(cells).lower():
            continue
        applicant = cells[1] if len(cells) > 1 else ""
        if not applicant:
            continue
        address, phone = split_phone(cells[2] if len(cells) > 2 else "")
        yield {
            "kind": HousingContractVisit.Kind.DECREE,
            "applicant_name": applicant[:255],
            "address": address,
            "phone": phone,
            "requisites": cells[0],
            "result": cells[3] if len(cells) > 3 else "",
            "source_row": number,
        }


def _parse_court(rows):
    for number, row in rows:
        cells = _cells(row)
        if "суда" in cells[0].lower() and not cells[1]:
            continue
        if cells[0].lower().startswith("дата решения"):
            continue
        applicant = cells[1] if len(cells) > 1 else ""
        if not applicant:
            continue
        address, phone = split_phone(cells[2] if len(cells) > 2 else "")
        yield {
            "kind": HousingContractVisit.Kind.COURT,
            "applicant_name": applicant[:255],
            "address": address,
            "phone": phone,
            "basis": cells[0],
            "result": cells[3] if len(cells) > 3 else "",
            "source_row": number,
        }


PARSERS = {
    "2024": _parse_2024,
    "2013-2023": _parse_archive,
    "согласие на вселение": _parse_move_in,
    "Постановления.": _parse_decrees_2024,
    "Коммернайм": _parse_commercial,
    "Служебный": _parse_service,
    "постановления": _parse_old_decrees,
    "Суд": _parse_court,
}


def import_contract_visits(path, *, subsystem=None) -> dict:
    path = Path(path)
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    subsystem = subsystem or Subsystem.objects.filter(code="uzhv").first()
    if subsystem is None:
        raise ValueError("Подсистема uzhv не найдена.")
    created = updated = 0
    by_sheet = {}
    with transaction.atomic():
        for sheet_name in workbook.sheetnames:
            parser = PARSERS.get(sheet_name)
            if parser is None:
                continue
            sheet = workbook[sheet_name]
            rows = list(enumerate(sheet.iter_rows(values_only=True), start=1))
            count = 0
            for item in parser(rows):
                item.setdefault("basis", "")
                item.setdefault("requisites", "")
                item.setdefault("executor", "")
                item.setdefault("notes", "")
                item.setdefault("phone", "")
                item.setdefault("address", "")
                item.setdefault("result", "")
                item.setdefault("contract_kind", "")
                item.setdefault("related_person", "")
                item["visited_on"] = item.get("visited_on")
                same_visit = None
                if item.get("applicant_name") and item.get("visited_on"):
                    same_visit = HousingContractVisit.objects.filter(
                        subsystem=subsystem,
                        applicant_name=item["applicant_name"],
                        address=item.get("address") or "",
                        visited_on=item.get("visited_on"),
                    ).first()
                if same_visit is not None:
                    source_row = item.pop("source_row")
                    for key, value in item.items():
                        setattr(same_visit, key, value)
                    same_visit.save()
                    item["source_row"] = source_row
                    count += 1
                    updated += 1
                    continue
                _, was_created = HousingContractVisit.objects.update_or_create(
                    subsystem=subsystem,
                    source_sheet=sheet_name[:64],
                    source_row=item.pop("source_row"),
                    defaults=item,
                )
                count += 1
                if was_created:
                    created += 1
                else:
                    updated += 1
            by_sheet[sheet_name] = count
    workbook.close()
    return {"created": created, "updated": updated, "sheets": by_sheet}

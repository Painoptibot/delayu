"""Виды договоров, основание, связь по помещению и поля заявления на приватизацию."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from delayu.models_uzhv import HousingContract
from delayu.services.uzhv_mfc_registry import (
    noted_due,
    office_code,
    registration_number,
    result_text,
)

DECISION_RE = re.compile(
    r"Номер решения:\s*(.+?)(?=\s*(?:Сотрудник|Архив|ugv:)|$)",
    re.IGNORECASE,
)
LEGACY_NUMBER_RE = re.compile(r"^ПРИВ (.+) #(\d+)$")
IMPORTED_MARK = "ugv:pr_service:"
SUCCESSOR_OF = {
    HousingContract.ContractType.SOCIAL: HousingContract.ContractType.ORPHAN,
    HousingContract.ContractType.PRIVATIZATION: HousingContract.ContractType.SOCIAL,
}
APPLICATION_FIELDS = [
    "mfc_number",
    "universal_number",
    "received_on",
    "execution_on",
    "result_on",
    "application_status",
    "contract_requisites",
]
IMPORTED_FIELDS = [
    "universal_number",
    "received_on",
    "execution_on",
    "result_on",
    "application_status",
    "contract_requisites",
]


def is_application(contract) -> bool:
    if contract.contract_type != HousingContract.ContractType.PRIVATIZATION:
        return False
    return not (contract.notes or "").startswith("dogovor1:")


def status_from_notes(notes: str, number: str) -> str:
    text = result_text(notes).strip().lower()
    if "возврат документ" in text:
        return HousingContract.ApplicationStatus.RETURNED
    if text.startswith("направлен ответ"):
        return HousingContract.ApplicationStatus.ANSWERED
    if text.startswith("отказ"):
        return HousingContract.ApplicationStatus.REFUSAL
    if text.startswith("договор"):
        return HousingContract.ApplicationStatus.CONTRACT
    if text.startswith("на рассмотрении") or (not text and office_code(number)):
        return HousingContract.ApplicationStatus.REVIEW
    return ""


def decision_text(notes: str) -> str:
    match = DECISION_RE.search(notes or "")
    return match.group(1).strip()[:255] if match else ""


_NOTE_MARKS = (
    "Результат:",
    "Дата исполнения:",
    "Номер решения:",
    "Архив:",
    "Сотрудник:",
)
_NUMBER_PREFIX = re.compile(r"^(\d[\d\-/]*)(.*)$")
_DAY = re.compile(r"\d{2}\.\d{2}\.\d{4}")


def note_sections(notes: str) -> dict:
    """Куски однострочной заметки переноса. Переносы строк в ней уже склеены."""
    text = notes or ""
    positions = []
    for mark in _NOTE_MARKS:
        at = text.find(mark)
        if at >= 0:
            positions.append((at, mark))
    positions.sort()
    found = {}
    for index, (at, mark) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        found[mark] = " ".join(text[at + len(mark):end].split())
    return found


def split_decision(decision: str) -> tuple[str, str]:
    """Номер и комментарий, который в старой строке шёл сразу за номером."""
    decision = " ".join((decision or "").split())
    match = _NUMBER_PREFIX.match(decision)
    if not match:
        return "", decision
    number, rest = match.group(1), match.group(2).strip()
    letters = sum(character.isalpha() for character in rest)
    if letters >= 3 or " " in rest:
        return number, rest.lstrip(" .-")
    return decision, ""


def contract_date_from_text(text: str, execution):
    found = []
    for item in _DAY.findall(text or ""):
        try:
            found.append(datetime.strptime(item, "%d.%m.%Y").date())
        except ValueError:
            continue
    if not found:
        return None
    other = [item for item in found if item != execution]
    return other[0] if other else found[0]


def staff_caption(notes: str) -> str:
    return note_sections(notes).get("Сотрудник:", "")


def _fold_name(value: str) -> str:
    return " ".join((value or "").lower().replace("ё", "е").split())


def match_staff_user(staff: str, users_by_surname: dict):
    bits = (staff or "").split()
    if not bits:
        return None
    found = users_by_surname.get(_fold_name(bits[0])) or []
    if len(found) != 1:
        return None
    user = found[0]
    if len(bits) > 1 and user.first_name:
        initial = bits[1][:1].lower().replace("ё", "е")
        first = _fold_name(user.first_name)[:1]
        if initial and first and initial != first:
            return None
    return user.pk


def separate_imported_details(contract, users_by_surname) -> bool:
    """Комментарий, архив, дата из текста и исполнитель. Уже заполненное не трогает."""
    notes = contract.notes or ""
    if IMPORTED_MARK not in notes or not is_application(contract):
        return False
    changed = False
    parts = note_sections(notes)
    decision = parts.get("Номер решения:", "")
    number, comment = split_decision(decision)
    current = " ".join((contract.contract_requisites or "").split())
    if comment and current == " ".join(decision.split()):
        contract.contract_requisites = number[:255]
        changed = True
    if comment and not (getattr(contract, "result_comment", "") or "").strip():
        contract.result_comment = comment
        changed = True
    archive = parts.get("Архив:", "")
    if archive and not (getattr(contract, "archive_place", "") or "").strip():
        contract.archive_place = archive[:64]
        changed = True
    if (
        contract.application_status == HousingContract.ApplicationStatus.CONTRACT
        and not contract.contract_on
    ):
        chosen = contract_date_from_text(decision, contract.execution_on)
        if chosen is not None:
            contract.contract_on = chosen
            changed = True
    if not contract.executor_id:
        user_id = match_staff_user(parts.get("Сотрудник:", ""), users_by_surname)
        if user_id:
            contract.executor_id = user_id
            changed = True
    return changed


def backfill_imported_details() -> dict:
    from django.contrib.auth import get_user_model

    users_by_surname = {}
    for user in get_user_model().objects.all():
        key = _fold_name(user.last_name)
        if key:
            users_by_surname.setdefault(key, []).append(user)
    updated = 0
    batch = []
    fields = [
        "contract_requisites",
        "result_comment",
        "archive_place",
        "contract_on",
        "executor_id",
    ]
    qs = HousingContract.objects.filter(
        contract_type=HousingContract.ContractType.PRIVATIZATION,
        notes__contains=IMPORTED_MARK,
    )
    for contract in qs.iterator(chunk_size=400):
        if separate_imported_details(contract, users_by_surname):
            batch.append(contract)
        if len(batch) >= 400:
            HousingContract.objects.bulk_update(batch, fields)
            updated += len(batch)
            batch = []
    if batch:
        HousingContract.objects.bulk_update(batch, fields)
        updated += len(batch)
    return {"updated": updated}


def promote_imported_journal(contract) -> bool:
    """Пустые поля журнала из заметки переноса. Уже заполненное не трогает."""
    notes = contract.notes or ""
    if IMPORTED_MARK not in notes or not is_application(contract):
        return False
    changed = False
    if not (contract.universal_number or "").strip():
        match = LEGACY_NUMBER_RE.match(contract.contract_number or "")
        number = match.group(1).strip()[:64] if match else ""
        if number and number != "б/н":
            contract.universal_number = number
            changed = True
    if not contract.received_on and contract.signed_at:
        contract.received_on = contract.signed_at
        changed = True
    if not contract.application_status:
        status = status_from_notes(notes, contract.contract_number or "")
        if status:
            contract.application_status = status
            changed = True
    if not contract.execution_on:
        due = noted_due(notes)
        if due is not None:
            contract.execution_on = due
            changed = True
    if not contract.result_on and contract.terminated_at:
        contract.result_on = contract.terminated_at
        changed = True
    if not (contract.contract_requisites or "").strip():
        decision = decision_text(notes)
        if decision:
            contract.contract_requisites = decision
            changed = True
    return changed


def backfill_imported_journal() -> int:
    updated = 0
    batch = []
    qs = HousingContract.objects.filter(
        contract_type=HousingContract.ContractType.PRIVATIZATION,
        notes__contains=IMPORTED_MARK,
    )
    for contract in qs.iterator(chunk_size=400):
        if promote_imported_journal(contract):
            batch.append(contract)
        if len(batch) >= 400:
            HousingContract.objects.bulk_update(batch, IMPORTED_FIELDS)
            updated += len(batch)
            batch = []
    if batch:
        HousingContract.objects.bulk_update(batch, IMPORTED_FIELDS)
        updated += len(batch)
    return updated


def apply_application_defaults(contract) -> bool:
    """Заполняет пустые поля заявления из уже записанных примечаний. Ничего не выдумывает."""
    if not is_application(contract):
        return False
    if IMPORTED_MARK in (contract.notes or ""):
        return promote_imported_journal(contract)
    changed = False
    number = contract.mfc_number or contract.contract_number or ""
    if not contract.mfc_number and office_code(contract.contract_number or ""):
        contract.mfc_number = registration_number(contract.contract_number)
        changed = True
    if not contract.application_status:
        status = status_from_notes(contract.notes, number)
        if status:
            contract.application_status = status
            changed = True
    if not contract.contract_requisites:
        decision = decision_text(contract.notes)
        if decision:
            contract.contract_requisites = decision
            changed = True
    if not contract.execution_on:
        due = noted_due(contract.notes)
        if due is None and contract.received_on:
            due = contract.received_on + timedelta(days=59)
        if due is not None:
            contract.execution_on = due
            changed = True
    return changed


def backfill_applications() -> int:
    updated = 0
    batch = []
    qs = HousingContract.objects.filter(
        contract_type=HousingContract.ContractType.PRIVATIZATION
    ).exclude(notes__startswith="dogovor1:")
    for contract in qs.iterator(chunk_size=400):
        if apply_application_defaults(contract):
            batch.append(contract)
        if len(batch) >= 400:
            HousingContract.objects.bulk_update(batch, APPLICATION_FIELDS)
            updated += len(batch)
            batch = []
    if batch:
        HousingContract.objects.bulk_update(batch, APPLICATION_FIELDS)
        updated += len(batch)
    return updated


def _fold(value: str) -> str:
    return " ".join((value or "").lower().replace("ё", "е").split())


def _gap_matches(address: str, earlier, later, tokens: list[str]) -> bool:
    if not tokens:
        return True
    parts = [address]
    for contract in (*earlier, *later):
        citizen = contract.citizen
        parts.extend(
            (
                contract.contract_number,
                citizen.last_name,
                citizen.first_name,
                citizen.middle_name,
            )
        )
    haystack = _fold(" ".join(part for part in parts if part))
    return all(token in haystack for token in tokens)


def link_gaps(subsystem, limit: int = 50, query: str = ""):
    """Пары на одном помещении, где продолжение ещё не отмечено."""
    tokens = _fold(query).split()
    rows = HousingContract.objects.filter(
        subsystem=subsystem,
        premise_id__isnull=False,
        contract_type__in=[
            HousingContract.ContractType.ORPHAN,
            HousingContract.ContractType.SOCIAL,
            HousingContract.ContractType.PRIVATIZATION,
        ],
    ).exclude(notes__startswith="dogovor1:").select_related("citizen", "premise", "premise__building")
    grouped: dict[int, dict[str, list]] = {}
    addresses: dict[int, str] = {}
    for contract in rows:
        bucket = grouped.setdefault(contract.premise_id, {})
        bucket.setdefault(contract.contract_type, []).append(contract)
        building = contract.premise.building
        addresses[contract.premise_id] = f"{building.address}, кв. {contract.premise.number}"
    gaps = []
    for premise_id, kinds in grouped.items():
        for later_type, earlier_type in SUCCESSOR_OF.items():
            earlier = kinds.get(earlier_type) or []
            later = kinds.get(later_type) or []
            if not earlier or not later:
                continue
            earlier_ids = {item.pk for item in earlier}
            pending = [
                item for item in later
                if item.predecessor_id not in earlier_ids
            ]
            if not pending:
                continue
            address = addresses.get(premise_id, "")
            if not _gap_matches(address, earlier, pending, tokens):
                continue
            gaps.append({
                "premise_id": premise_id,
                "address": address,
                "earlier_label": dict(HousingContract.ContractType.choices).get(earlier_type, earlier_type),
                "later_label": dict(HousingContract.ContractType.choices).get(later_type, later_type),
                "earlier": earlier,
                "later": pending,
            })
            if len(gaps) >= limit:
                return gaps
    return gaps


def link_unambiguous(subsystem) -> int:
    """Ставит предшественника только там, где на помещении ровно одна пара."""
    updated = 0
    for gap in link_gaps(subsystem, limit=100000):
        earlier = gap["earlier"]
        later = gap["later"]
        if len(earlier) != 1 or len(later) != 1:
            continue
        item = later[0]
        previous = earlier[0]
        if item.predecessor_id == previous.pk:
            continue
        item.predecessor = previous
        item.save(update_fields=["predecessor"])
        updated += 1
    return updated

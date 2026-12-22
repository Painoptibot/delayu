"""Примечание договора: служебная метка и типовые поля, склеенные без перевода строки."""
from __future__ import annotations

import re

FIELDS = (
    "Вид договора",
    "Основание заключения",
    "Результат",
    "Дата исполнения",
    "Номер решения",
    "Сотрудник",
    "Архив",
    "Предыдущая запись",
    "Связанных помещений",
    "Стороны",
)

_MARKER = re.compile(r"(?:ugv:pr_service|ugv:re_dogovor|dogovor1):\d+")
_LABELS = re.compile(r"(" + "|".join(re.escape(name) for name in sorted(FIELDS, key=len, reverse=True)) + r")\s*:\s*")


def present_contract_notes(notes: str) -> dict:
    text = _MARKER.sub(" ", notes or "")
    parts = _LABELS.split(text)
    prose = " ".join(parts[0].split())
    rows = []
    index = 1
    while index + 1 < len(parts):
        value = " ".join(parts[index + 1].split())
        if value:
            rows.append({"label": parts[index], "value": value})
        index += 2
    return {"rows": rows, "prose": prose}

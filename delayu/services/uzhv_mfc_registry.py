"""Реестр пакетов, которые передают в МФЦ."""
from __future__ import annotations

import io
import re
from datetime import date, datetime, timedelta

from delayu.models_uzhv import HousingContract

OFFICE_RE = re.compile(r"(\d+)-(\d{2})-(\d+)")
RESULT_RE = re.compile(
    r"Результат:\s*(.+?)(?=\s*(?:Дата исполнения|Номер решения|Сотрудник|Архив|ugv:)|$)",
    re.IGNORECASE,
)
DUE_RE = re.compile(r"Дата исполнения:\s*(\d{2}\.\d{2}\.\d{4})")


def office_code(number: str) -> str:
    match = OFFICE_RE.search(number or "")
    return match.group(3) if match else ""


def registration_number(number: str) -> str:
    match = OFFICE_RE.search(number or "")
    return match.group(0) if match else (number or "")


def short_name(citizen) -> str:
    initials = ""
    if citizen.first_name:
        initials += citizen.first_name[:1].upper() + "."
    if citizen.middle_name:
        initials += citizen.middle_name[:1].upper() + "."
    return f"{citizen.last_name} {initials}".strip()


def result_text(notes: str) -> str:
    match = RESULT_RE.search(notes or "")
    return match.group(1).strip() if match else ""


def under_review(result: str, number: str = "") -> bool:
    """По умолчанию заявление на рассмотрении, пока нет отказа или договора."""
    text = (result or "").strip().lower()
    if text.startswith("на рассмотрении"):
        return True
    if text.startswith("отказ") or text.startswith("договор"):
        return False
    return bool(text == "" and office_code(number))


def execution_on(notes: str, signed_at, number: str = ""):
    """Дата исполнения из карточки, иначе регистрация плюс 59 календарных дней."""
    match = DUE_RE.search(notes or "")
    if match:
        return datetime.strptime(match.group(1), "%d.%m.%Y").date()
    if signed_at and office_code(number):
        return signed_at + timedelta(days=59)
    return None


def noted_due(notes: str):
    match = DUE_RE.search(notes or "")
    if not match:
        return None
    return datetime.strptime(match.group(1), "%d.%m.%Y").date()


def is_reviewing(contract) -> bool:
    status = getattr(contract, "application_status", "") or ""
    if status:
        return status == HousingContract.ApplicationStatus.REVIEW
    return under_review(result_text(contract.notes), contract.contract_number or "")


def case_tone(contract, today: date | None = None) -> str:
    """Жёлтый — рассмотрение и срок в ближайшие 7 дней. Красный — сегодня или просрочка."""
    today = today or date.today()
    if not is_reviewing(contract):
        return ""
    due = getattr(contract, "execution_on", None) or execution_on(
        contract.notes, contract.signed_at, contract.mfc_number or contract.contract_number
    )
    if due is None:
        return ""
    if due <= today:
        return "danger"
    if due <= today + timedelta(days=7):
        return "warning"
    return ""


def _privatization(subsystem):
    return HousingContract.objects.filter(
        subsystem=subsystem,
        contract_type=HousingContract.ContractType.PRIVATIZATION,
    )


def contract_office(contract) -> str:
    return office_code(getattr(contract, "mfc_number", "") or "") or office_code(contract.contract_number)


MFC_CLASSIFIER = "uzhv_mfc"


def mfc_directory(subsystem):
    """Справочник отделений в общем разделе НСИ. Отдельной таблицы и пункта меню нет."""
    from delayu.models import NSIClassifier, NSIValue

    classifier, _ = NSIClassifier.objects.get_or_create(
        subsystem=subsystem,
        code=MFC_CLASSIFIER,
        defaults={
            "name": "Отделения МФЦ",
            "description": (
                "Код — цифры в конце номера МФЦ. Название отделения заполняется здесь. "
                "В расписку попадают только действующие значения."
            ),
        },
    )
    if classifier.values.exists():
        return classifier
    seen = set()
    order = 0
    numbers = _privatization(subsystem).values_list("contract_number", "mfc_number")
    for number, mfc in numbers.iterator(chunk_size=500):
        code = office_code(mfc) or office_code(number)
        if not code or code in seen:
            continue
        seen.add(code)
        order += 1
        NSIValue.objects.create(
            classifier=classifier,
            code=code,
            name=code,
            sort_order=order,
            is_active=True,
        )
    return classifier


def ru_noun(number: int, one: str, few: str, many: str) -> str:
    value = abs(int(number))
    if 11 <= value % 100 <= 14:
        return many
    tail = value % 10
    if tail == 1:
        return one
    if 2 <= tail <= 4:
        return few
    return many


def office_choices(subsystem, today: date | None = None) -> list[tuple]:
    """Действующие отделения НСИ, число дел и сколько из них красные или жёлтые."""
    today = today or date.today()
    classifier = mfc_directory(subsystem)
    offices = list(classifier.values.filter(is_active=True))
    known = {office.code for office in offices}
    counts: dict[str, int] = {}
    tones: dict[str, dict[str, int]] = {}
    contracts = _privatization(subsystem).only(
        "contract_number", "notes", "mfc_number", "application_status", "signed_at", "execution_on"
    )
    for contract in contracts.iterator(chunk_size=500):
        code = contract_office(contract)
        if code not in known or not is_reviewing(contract):
            continue
        counts[code] = counts.get(code, 0) + 1
        tone = case_tone(contract, today)
        if tone in ("danger", "warning"):
            bucket = tones.setdefault(code, {"danger": 0, "warning": 0})
            bucket[tone] += 1
    offices.sort(key=lambda office: (int(office.code) if office.code.isdigit() else 10**9, office.code))
    return [
        (
            office,
            counts.get(office.code, 0),
            tones.get(office.code) or {"danger": 0, "warning": 0},
            ru_noun(counts.get(office.code, 0), "дело", "дела", "дел"),
        )
        for office in offices
    ]


def registry_rows(subsystem, offices: set[str], today: date | None = None):
    """Дела на рассмотрении, чей номер МФЦ заканчивается на выбранный код."""
    today = today or date.today()
    rows = []
    contracts = (
        _privatization(subsystem)
        .select_related("citizen")
        .order_by("signed_at", "contract_number")
    )
    for contract in contracts:
        code = contract_office(contract)
        if not code or code not in offices:
            continue
        result = result_text(contract.notes)
        if not is_reviewing(contract):
            continue
        due = contract.execution_on or execution_on(
            contract.notes, contract.signed_at, contract.mfc_number or contract.contract_number
        )
        rows.append({
            "contract": contract,
            "office": code,
            "registration": contract.mfc_number or registration_number(contract.contract_number),
            "applicant": short_name(contract.citizen),
            "appendix": result or "На рассмотрении",
            "due": due,
            "tone": case_tone(contract, today),
        })
    return rows


def registry_file(rows, transfer_on: date, subsystem=None, fmt: str = "docx", signer: str = "", office_names=None):
    from delayu.services.uzhv_documents import (
        fill_docx_bytes,
        get_uzhv_print_template,
        text_to_pdf_bytes,
    )
    from delayu.services.uzhv_export import rows_to_xlsx_bytes
    from delayu.services.uzhv_file_templates import mfc_layout as load_layout

    tpl = get_uzhv_print_template(subsystem, "uzhv_mfc_registry") if subsystem is not None else None
    chosen = (fmt or getattr(tpl, "output_format", "") or "docx").lower()
    layout = load_layout(subsystem, transfer_on)
    header = layout["columns"]
    table_rows = [header]
    for index, row in enumerate(rows, start=1):
        table_rows.append([index, row["registration"], row["applicant"], row["appendix"]])
    office_line = ""
    if office_names:
        office_line = "Отделения: " + ", ".join(
            f"{code} {name}".strip() for code, name in office_names.items()
        )
    sign_line = f"Исполнитель: {signer}. Дата формирования: {transfer_on:%d.%m.%Y}." if signer or transfer_on else ""
    plain = "\n".join(
        [layout["title"], layout["intro"], office_line, layout["heading"], layout["lead"], ""]
        + [" | ".join(str(cell) for cell in line) for line in table_rows]
        + ["", sign_line]
        + layout["footer"]
    )
    stored = getattr(tpl, "template_file", None) if tpl else None
    file_bytes = b""
    if stored:
        try:
            stored.open("rb")
            file_bytes = stored.read()
        except Exception:
            file_bytes = b""
        finally:
            try:
                stored.close()
            except Exception:
                pass
    if chosen == "txt":
        return plain.encode("utf-8"), "text/plain; charset=utf-8", "txt"
    if chosen == "xlsx":
        return rows_to_xlsx_bytes(table_rows, sheet_title="МФЦ"), (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ), "xlsx"
    if chosen == "pdf":
        return text_to_pdf_bytes(layout["title"], plain), "application/pdf", "pdf"
    if file_bytes[:2] == b"PK":
        filled = fill_docx_bytes(file_bytes, {"transfer_on": transfer_on.strftime("%d.%m.%Y")})
        from docx import Document

        document = Document(io.BytesIO(filled))
        if document.tables:
            table = document.tables[0]
            while len(table.rows) > 1:
                table._tbl.remove(table.rows[-1]._tr)
            for line in table_rows[1:]:
                cells = table.add_row().cells
                for cell, value in zip(cells, line):
                    cell.text = str(value)
        else:
            table = document.add_table(rows=1, cols=4)
            for cell, text in zip(table.rows[0].cells, header):
                cell.text = text
            for line in table_rows[1:]:
                cells = table.add_row().cells
                for cell, value in zip(cells, line):
                    cell.text = str(value)
        buffer = io.BytesIO()
        document.save(buffer)
        return buffer.getvalue(), (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ), "docx"
    return registry_docx(rows, transfer_on, subsystem), (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ), "docx"


def registry_docx(rows, transfer_on: date, subsystem=None) -> bytes:
    from docx import Document
    from docx.shared import Cm, Pt

    from delayu.services.uzhv_file_templates import mfc_layout

    layout = mfc_layout(subsystem, transfer_on)
    document = Document()
    section = document.sections[0]
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.5)
    title = document.add_paragraph()
    run = title.add_run(layout["title"])
    run.bold = True
    document.add_paragraph(layout["intro"])
    heading = document.add_paragraph()
    heading_run = heading.add_run(layout["heading"])
    heading_run.bold = True
    document.add_paragraph(layout["lead"])
    table = document.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, layout["columns"]):
        cell.text = text
        for paragraph in cell.paragraphs:
            for item in paragraph.runs:
                item.bold = True
                item.font.size = Pt(10)
    for index, row in enumerate(rows, start=1):
        cells = table.add_row().cells
        values = (str(index), row["registration"], row["applicant"], row["appendix"])
        for cell, text in zip(cells, values):
            cell.text = text
    document.add_paragraph("")
    for block in layout["footer"]:
        for line in block.split("\n"):
            document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()

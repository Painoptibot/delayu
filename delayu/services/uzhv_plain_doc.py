"""Печатные формы УЖВ как файл Word: текст и таблицы, без ссылок и шапки сайта."""

from __future__ import annotations

import io
from datetime import date, datetime

from django.http import HttpResponse
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from delayu.services.uzhv_journal import clerk_brief, package_lines, premise_caption


def docx_response(payload: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(
        payload,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in filename) or "document"
    response["Content-Disposition"] = f'attachment; filename="{safe}.docx"'
    return response


def _day(value) -> str:
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    return ""


def _font(run, size=12, bold=False):
    run.bold = bold
    run.font.size = Pt(size)
    run.font.name = "Times New Roman"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")


def _paragraph(document, text, *, size=12, bold=False, space_after=6):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(space_after)
    paragraph.paragraph_format.space_before = Pt(0)
    run = paragraph.add_run(text or "")
    _font(run, size, bold)
    return paragraph


def _cell(cell, text, *, bold=False):
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_after = Pt(0)
    run = paragraph.add_run(text or "—")
    _font(run, 12, bold)


def _table(document, headers, rows):
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for cell, header in zip(table.rows[0].cells, headers):
        _cell(cell, header, bold=True)
    for row in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            _cell(cell, value)
    document.add_paragraph()


def _document():
    document = Document()
    section = document.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(1.8)
    section.right_margin = Cm(1.8)
    section.top_margin = Cm(1.8)
    section.bottom_margin = Cm(1.8)
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    return document


def _save(document) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def memo_docx(brief: dict) -> bytes:
    document = _document()
    _paragraph(document, "Памятка заявителю", size=14, bold=True, space_after=12)
    _paragraph(document, brief.get("say") or "")
    _paragraph(document, f"Номер дела: {brief.get('number') or '—'}")
    _paragraph(document, f"Плановая дата исполнения: {brief.get('execution') or '—'}")
    _paragraph(document, f"Ведёт: {brief.get('executor') or '—'}")
    missing = brief.get("missing") or []
    if missing:
        _paragraph(document, "Не хватает:", bold=True)
        for title in missing:
            _paragraph(document, f"— {title}", space_after=2)
    return _save(document)


def _address(premise, contract=None) -> str:
    if contract is not None:
        street = (getattr(contract, "case_street", "") or "").strip()
        house = (getattr(contract, "case_house", "") or "").strip()
        flat = (getattr(contract, "case_flat", "") or "").strip()
        if street or house or flat:
            parts = [street, house]
            if flat:
                parts.append(f"кв. {flat}")
            text = ", ".join(part for part in parts if part)
            if text:
                return text
    if premise is None:
        return "Адрес не указан"
    caption = premise_caption(premise)
    parts = [caption.get("street") or "", caption.get("house") or ""]
    flat = caption.get("flat") or ""
    if flat:
        parts.append(f"кв. {flat}")
    text = ", ".join(part for part in parts if part)
    return text or str(premise)


def application_docx(contract, family, lines) -> bytes:
    document = _document()
    number = (contract.universal_number or contract.contract_number or "").strip()
    _paragraph(document, "Заявление на приватизацию", size=14, bold=True, space_after=12)
    _paragraph(document, f"Номер дела: {number or '—'}")
    _paragraph(document, f"Дата регистрации: {_day(contract.received_on or contract.signed_at) or '—'}")
    clock = contract.registered_time.strftime("%H:%M") if contract.registered_time else ""
    if clock:
        _paragraph(document, f"Время регистрации: {clock}")
    _paragraph(document, f"Дата исполнения: {_day(contract.execution_on) or '—'}")
    _paragraph(document, f"Номер РК в ДЕЛО: {contract.delo_number or '—'}")
    if contract.mfc_number:
        _paragraph(document, f"Номер МФЦ: {contract.mfc_number}")
    _paragraph(document, f"Адрес: {_address(contract.premise, contract)}")
    people = []
    for row in family:
        member = row["member"]
        name = " ".join(
            part
            for part in (member.last_name, member.first_name, member.middle_name)
            if part
        )
        people.append((name or "—", member.kinship or "—", "да" if row["chosen"] else "нет"))
    if people:
        _paragraph(document, "Заявители", bold=True)
        _table(document, ("ФИО", "Родство", "В услуге"), people)
    _paragraph(document, "Пакет документов", bold=True)
    _table(
        document,
        ("Документ", "В пакете"),
        [(line.title, "да" if line.present else "нет") for line in lines],
    )
    if contract.contract_on or contract.contract_requisites:
        _paragraph(
            document,
            "Договор: "
            + ", ".join(
                part
                for part in (
                    contract.contract_requisites,
                    _day(contract.contract_on),
                )
                if part
            ),
        )
    status = contract.get_application_status_display() if contract.application_status else ""
    if status:
        _paragraph(document, f"Результат: {status}")
    if contract.refusal_reason:
        _paragraph(document, f"Причина отказа: {contract.refusal_reason}")
    executor = ""
    if contract.executor_id:
        person = contract.executor
        executor = " ".join(part for part in (person.last_name, person.first_name) if part).strip()
        executor = executor or person.username
    if executor:
        _paragraph(document, f"Ведёт: {executor}")
    return _save(document)


def sheets_docx(sheets) -> bytes:
    document = _document()
    for index, item in enumerate(sheets):
        if index:
            document.add_page_break()
        contract = item["contract"]
        _paragraph(
            document,
            f"{contract.get_contract_type_display()} {contract.contract_number}",
            size=14,
            bold=True,
            space_after=12,
        )
        _paragraph(document, _address(contract.premise, contract))
        _paragraph(
            document,
            f"Поступило {_day(contract.received_on) or '—'}, исполнить {_day(contract.execution_on) or '—'}.",
        )
        people = [
            (person.get("name") or "—", _day(person.get("birth")) or "—")
            for person in item.get("people") or []
        ]
        _paragraph(document, "Заявители", bold=True)
        _table(document, ("Заявитель", "Дата рождения"), people or [("—", "—")])
    if not sheets:
        _paragraph(document, "Заявления не выбраны.")
    return _save(document)


def registry_docx(title, headers, rows) -> bytes:
    document = _document()
    _paragraph(document, title, size=14, bold=True, space_after=12)
    if rows:
        _table(document, headers, rows)
    else:
        _paragraph(document, "Записей нет.")
    return _save(document)


def saved_memo(contract) -> bytes:
    lines = package_lines(contract)
    executor = ""
    if contract.executor_id:
        person = contract.executor
        executor = " ".join(part for part in (person.last_name, person.first_name) if part).strip()
        executor = executor or person.username
    number = (contract.universal_number or contract.contract_number or "").strip()
    brief = clerk_brief(lines, number=number, execution=contract.execution_on, executor=executor)
    return memo_docx(brief)

from datetime import date
from io import BytesIO
from types import SimpleNamespace

from docx import Document

from delayu.services.uzhv_plain_doc import memo_docx, registry_docx, sheets_docx


def _text(payload):
    document = Document(BytesIO(payload))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


def test_memo_is_a_word_file_without_links():
    payload = memo_docx(
        {
            "say": "Дело 10-12.290. Не хватает 2 документа. Плановая дата исполнения — 13.02.2026.",
            "number": "10-12.290",
            "execution": "13.02.2026",
            "executor": "",
            "missing": ["Паспорт заявителя", "Выписка из ЕГРН"],
        }
    )
    assert payload[:2] == b"PK"
    text = _text(payload)
    assert "Памятка заявителю" in text
    assert "Паспорт заявителя" in text
    assert "http" not in text
    assert "href" not in text


def test_registry_table_has_no_page_chrome():
    payload = registry_docx(
        "Реестр договоров за 2026",
        ("Дата", "Номер"),
        [("01.02.2026", "10-2.1")],
    )
    text = _text(payload)
    assert "Реестр договоров за 2026" in text
    assert "10-2.1" in text
    assert "Печать" not in text
    assert "http" not in text


def test_application_sheet_lists_people_as_text():
    contract = SimpleNamespace(
        get_contract_type_display=lambda: "Приватизация (П)",
        contract_number="10-12.290",
        premise=None,
        premise_id=None,
        received_on=date(2026, 1, 15),
        execution_on=date(2026, 3, 15),
    )
    payload = sheets_docx(
        [{"contract": contract, "people": [{"name": "Иванов Иван", "birth": date(1980, 5, 1)}]}]
    )
    text = _text(payload)
    assert "Приватизация (П) 10-12.290" in text
    assert "Иванов Иван" in text
    assert "01.05.1980" in text
    assert "http" not in text

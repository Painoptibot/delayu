"""Заполнение шаблонов Word: подстановки, повторяемые строки таблиц, условные блоки.

Синтаксис шаблона:
- ``{{ путь.к.значению }}`` и фильтры ``{{ сумма|money }}``, ``{{ дата|date }}``, ``|upper``, ``|lower``;
- строка таблицы с ``{% for x in список %}`` повторяется для каждого элемента, внутри строки доступен ``x``;
- абзацы между ``{% if путь %}`` (или ``{% if not путь %}``) и ``{% endif %}`` остаются, только если
  условие истинно; маркеры пишутся отдельными абзацами в теле документа;
- внутри одного абзаца ``{% if путь %}текст{% endif %}`` выводит текст по тому же правилу.

Значения берутся из словарей и атрибутов, методы не вызываются.
"""

from __future__ import annotations

import copy
import io
import re
from datetime import date, datetime
from decimal import Decimal

PLACEHOLDER_RE = re.compile(r"\{\{\s*([\w.]+)\s*(?:\|\s*(\w+))?\s*\}\}")
FOR_RE = re.compile(r"\{%\s*for\s+(\w+)\s+in\s+([\w.]+)\s*%\}")
IF_RE = re.compile(r"^\{%\s*if\s+(not\s+)?([\w.]+)\s*%\}$")
ENDIF_RE = re.compile(r"^\{%\s*endif\s*%\}$")
INLINE_IF_RE = re.compile(r"\{%\s*if\s+(not\s+)?([\w.]+)\s*%\}(.*?)\{%\s*endif\s*%\}", re.DOTALL)

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class TemplateError(ValueError):
    pass


def resolve(path: str, context: dict):
    value = context
    for part in path.split("."):
        if value is None:
            return None
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, (list, tuple)) and part.isdigit():
            index = int(part)
            value = value[index] if index < len(value) else None
        else:
            if part.startswith("_"):
                return None
            value = getattr(value, part, None)
            if callable(value):
                return None
    return value


def money(value) -> str:
    if value in (None, ""):
        return ""
    amount = Decimal(str(value))
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",")


def format_value(value, filter_name: str | None = None) -> str:
    if filter_name == "money":
        return money(value)
    if value is None:
        return ""
    if filter_name == "date" or isinstance(value, (date, datetime)):
        if isinstance(value, datetime):
            return value.strftime("%d.%m.%Y")
        if isinstance(value, date):
            return value.strftime("%d.%m.%Y")
        return str(value)
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f")
        return text.replace(".", ",")
    text = str(value)
    if filter_name == "upper":
        return text.upper()
    if filter_name == "lower":
        return text.lower()
    return text


def render_text(text: str, context: dict) -> str:
    def inline_if(m):
        value = bool(resolve(m.group(2), context))
        return m.group(3) if value != bool(m.group(1)) else ""

    text = INLINE_IF_RE.sub(inline_if, text)
    return PLACEHOLDER_RE.sub(lambda m: format_value(resolve(m.group(1), context), m.group(2)), text)


def _paragraph_text(p_el) -> str:
    return "".join(t.text or "" for t in p_el.iter(f"{W_NS}t"))


def _set_paragraph_text(p_el, text: str) -> None:
    texts = list(p_el.iter(f"{W_NS}t"))
    if not texts:
        return
    texts[0].text = text
    texts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for t in texts[1:]:
        t.text = ""


def _render_paragraph(p_el, context: dict) -> None:
    text = _paragraph_text(p_el)
    if "{{" in text or "{%" in text:
        _set_paragraph_text(p_el, render_text(FOR_RE.sub("", text), context))


def _render_container(element, context: dict) -> None:
    """Рендерит абзацы и таблицы внутри элемента (тело, ячейка, колонтитул)."""
    _apply_conditions(element, context)
    for child in list(element):
        if child.tag == f"{W_NS}p":
            _render_paragraph(child, context)
        elif child.tag == f"{W_NS}tbl":
            _render_table(child, context)
        elif child.tag == f"{W_NS}sdt":
            for p in child.iter(f"{W_NS}p"):
                _render_paragraph(p, context)


def _render_table(tbl, context: dict) -> None:
    for tr in list(tbl.iter(f"{W_NS}tr")):
        if tr.getparent() is not tbl:
            continue
        match = FOR_RE.search(_paragraph_text(tr))
        if not match:
            for tc in tr.iter(f"{W_NS}tc"):
                if tc.getparent() is tr:
                    _render_container(tc, context)
            continue
        var, path = match.groups()
        items = resolve(path, context) or []
        for item in items:
            clone = copy.deepcopy(tr)
            local = {**context, var: item}
            for tc in clone.iter(f"{W_NS}tc"):
                if tc.getparent() is clone:
                    _render_container(tc, local)
            tr.addprevious(clone)
        tbl.remove(tr)


def _apply_conditions(element, context: dict) -> None:
    stack: list[bool] = []
    for child in list(element):
        if child.tag == f"{W_NS}p":
            text = _paragraph_text(child).strip()
            m = IF_RE.match(text)
            if m:
                value = bool(resolve(m.group(2), context))
                stack.append(not value if m.group(1) else value)
                element.remove(child)
                continue
            if ENDIF_RE.match(text):
                if not stack:
                    raise TemplateError("{% endif %} без {% if %}")
                stack.pop()
                element.remove(child)
                continue
        if stack and not all(stack) and child.tag != f"{W_NS}sectPr":
            element.remove(child)
    if stack:
        raise TemplateError("Не закрыт блок {% if %}")


def render_docx(source: bytes, context: dict) -> bytes:
    from docx import Document

    document = Document(io.BytesIO(source))
    _render_container(document.element.body, context)
    for section in document.sections:
        for part in (section.header, section.footer):
            if part is not None and not part.is_linked_to_previous:
                _render_container(part._element, context)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def placeholders(source: bytes) -> list[str]:
    """Список меток шаблона — для подсказки при редактировании."""
    from docx import Document

    document = Document(io.BytesIO(source))
    text = "\n".join(_paragraph_text(p) for p in document.element.body.iter(f"{W_NS}p"))
    found = {m.group(1) for m in PLACEHOLDER_RE.finditer(text)}
    found |= {m.group(2) for m in FOR_RE.finditer(text)}
    return sorted(found)

"""Отчётные формы контура «АИС Имущество» (P09): каталог по альбому БФТ, построители таблиц, выгрузка XLSX/CSV/ODS.

Каждая форма — таблица (Table), которую строит функция по параметрам. Формы, формируемые
из карточки (выписка, акт сверки, претензия), представлены в каталоге ссылкой на экран.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape

from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from delayu.models import (
    Claim,
    FinancialObligation,
    LeaseContract,
    ObligationTerms,
    PropertyEncumbrance,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyValue,
    PropertyVersion,
)
from delayu.services import property_settlement as st
from delayu.services.property_accrual import money as q2
from delayu.services.property_registry import (
    SUBSECTIONS,
    attr_display,
    kind_attrs,
    subsection_for,
)

ZERO = Decimal(0)
PREVIEW_ROWS = 200
CHUNK = 2000
V = PropertyValue.Kind


class ReportError(ValueError):
    pass


# --- Таблица и выгрузка ----------------------------------------------------------------------

@dataclass(frozen=True)
class Col:
    label: str
    kind: str = "text"  # text | int | number | money | date


@dataclass
class Table:
    title: str
    columns: list[Col]
    rows: list[list]
    totals: list | None = None
    subtitle: str = ""
    notes: list[str] = field(default_factory=list)


def _cell_text(value, kind: str) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, date):
        return f"{value:%d.%m.%Y}"
    if kind == "money" and isinstance(value, (Decimal, int, float)):
        return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",")
    if isinstance(value, (Decimal, float)):
        return format(Decimal(str(value)).normalize(), "f").replace(".", ",")
    if isinstance(value, bool):
        return "да" if value else "нет"
    return str(value)


def display_rows(table: Table, limit: int = PREVIEW_ROWS) -> list[list[str]]:
    return [[_cell_text(v, c.kind) for v, c in zip(row, table.columns, strict=False)] for row in table.rows[:limit]]


def display_totals(table: Table) -> list[str] | None:
    if table.totals is None:
        return None
    return [_cell_text(v, c.kind) for v, c in zip(table.totals, table.columns, strict=False)]


def to_xlsx(table: Table) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", table.title)[:31].strip() or "Отчёт")
    bold = Font(bold=True)
    head = WriteOnlyCell(ws, value=table.title)
    head.font = Font(bold=True, size=12)
    ws.append([head])
    if table.subtitle:
        ws.append([table.subtitle])
    header = []
    for c in table.columns:
        cell = WriteOnlyCell(ws, value=c.label)
        cell.font = bold
        header.append(cell)
    ws.append(header)
    formats = {"money": "#,##0.00", "number": "#,##0.##", "int": "0", "date": "DD.MM.YYYY"}

    def cells(values, font=None):
        out = []
        for value, col in zip(values, table.columns, strict=False):
            cell = WriteOnlyCell(ws, value=value if value != "" else None)
            if col.kind in formats and value not in (None, ""):
                cell.number_format = formats[col.kind]
            if font:
                cell.font = font
            out.append(cell)
        return out

    for row in table.rows:
        ws.append(cells(row))
    if table.totals is not None:
        ws.append(cells(table.totals, bold))
    for note in table.notes:
        ws.append([note])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_csv(table: Table) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow([c.label for c in table.columns])
    for row in table.rows:
        writer.writerow([_cell_text(v, c.kind).replace("\u00a0", " ") if c.kind != "money" else
                         (str(v).replace(".", ",") if v not in (None, "") else "")
                         for v, c in zip(row, table.columns, strict=False)])
    if table.totals is not None:
        writer.writerow([_cell_text(v, c.kind) if c.kind != "money" else (str(v).replace(".", ",") if v not in (None, "") else "")
                         for v, c in zip(table.totals, table.columns, strict=False)])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


_ODS_MANIFEST = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
    '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
    '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
    "</manifest:manifest>"
)


def _ods_cell(value, kind: str) -> str:
    if value is None or value == "":
        return "<table:table-cell/>"
    if isinstance(value, date):
        return (f'<table:table-cell office:value-type="date" office:date-value="{value.isoformat()}">'
                f"<text:p>{value:%d.%m.%Y}</text:p></table:table-cell>")
    if isinstance(value, (Decimal, int, float)) and not isinstance(value, bool):
        return (f'<table:table-cell office:value-type="float" office:value="{value}">'
                f"<text:p>{escape(_cell_text(value, kind))}</text:p></table:table-cell>")
    return f'<table:table-cell office:value-type="string"><text:p>{escape(_cell_text(value, kind))}</text:p></table:table-cell>'


def to_ods(table: Table) -> bytes:
    def row(values, kinds):
        return "<table:table-row>" + "".join(_ods_cell(v, k) for v, k in zip(values, kinds, strict=False)) + "</table:table-row>"

    kinds = [c.kind for c in table.columns]
    parts = [row([table.title], ["text"])]
    if table.subtitle:
        parts.append(row([table.subtitle], ["text"]))
    parts.append(row([c.label for c in table.columns], ["text"] * len(kinds)))
    parts += [row(r, kinds) for r in table.rows]
    if table.totals is not None:
        parts.append(row(table.totals, kinds))
    parts += [row([n], ["text"]) for n in table.notes]
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
        f'<office:body><office:spreadsheet><table:table table:name="{escape(table.title[:31], {chr(34): "&quot;"})}">'
        + "".join(parts)
        + "</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.spreadsheet",
                    compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/manifest.xml", _ODS_MANIFEST, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


EXPORTERS = {
    "xlsx": (to_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "csv": (to_csv, "text/csv; charset=utf-8"),
    "ods": (to_ods, "application/vnd.oasis.opendocument.spreadsheet"),
}


def export(table: Table, fmt: str) -> tuple[bytes, str]:
    if fmt not in EXPORTERS:
        raise ReportError("Неизвестный формат выгрузки")
    writer, content_type = EXPORTERS[fmt]
    return writer(table), content_type


# --- Параметры -------------------------------------------------------------------------------

DATE_TOKENS = {
    "today": "Текущая дата",
    "month_start": "Начало текущего месяца",
    "prev_month_start": "Начало прошлого месяца",
    "prev_month_end": "Конец прошлого месяца",
    "quarter_start": "Начало квартала",
    "year_start": "Начало года",
}


def resolve_date(value: str, today: date | None = None) -> date | None:
    today = today or timezone.localdate()
    value = (value or "").strip()
    if value == "today":
        return today
    if value == "month_start":
        return today.replace(day=1)
    if value == "prev_month_end":
        return today.replace(day=1) - timedelta(days=1)
    if value == "prev_month_start":
        return (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    if value == "quarter_start":
        return today.replace(month=(today.month - 1) // 3 * 3 + 1, day=1)
    if value == "year_start":
        return today.replace(month=1, day=1)
    return parse_date(value) if value else None


@dataclass(frozen=True)
class Param:
    code: str
    label: str
    kind: str = "date"  # date | choice
    default: str = "today"
    choices: tuple = ()


GROUP_CHOICES = (("", "Все виды договоров"), *((code, label) for code, (label, _) in st.GROUPS.items()))
SUBSECTION_CHOICES = (("", "Все подразделы"), *((code, f"{code}. {label}") for code, label in SUBSECTIONS.items()))
TREASURY_CHOICES = (
    ("land", "Земельные участки казны"),
    ("realty", "Объекты недвижимости казны, кроме ЗУ"),
    ("movable", "Движимое имущество казны"),
)
SUBJECT_CHOICES = (
    ("holders", "Правообладатели"),
    ("institutions", "Муниципальные учреждения"),
    ("enterprises", "Муниципальные унитарные предприятия"),
)

ON_DATE = Param("on_date", "На дату")
START = Param("start", "Период с", default="year_start")
END = Param("end", "Период по")
GROUP = Param("group", "Вид договоров", "choice", "", GROUP_CHOICES)


def parse_params(report: Report, data, today: date | None = None) -> tuple[dict, dict, list[str]]:
    """Возвращает (значения, исходные строки, ошибки). Даты принимают ISO или относительные метки."""
    values, raw, errors = {}, {}, []
    for p in report.params:
        text = (data.get(p.code) or "").strip() if data is not None else ""
        if not text:
            text = p.default
        raw[p.code] = text
        if p.kind == "date":
            day = resolve_date(text, today)
            if day is None:
                errors.append(f"{p.label}: неверная дата")
            values[p.code] = day
        else:
            allowed = {c for c, _ in p.choices}
            if text not in allowed:
                errors.append(f"{p.label}: недопустимое значение")
                text = p.default
            values[p.code] = text
    if values.get("start") and values.get("end") and values["start"] > values["end"]:
        errors.append("Начало периода позже окончания")
    return values, raw, errors


# --- Общие выборки по реестру ------------------------------------------------------------------

def _chunks(items: list, size: int = CHUNK):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def objects_on(subsystem, day: date, subsections=None):
    qs = PropertyObject.objects.filter(subsystem=subsystem, included_at__lte=day).exclude(excluded_at__lte=day)
    if subsections:
        qs = qs.filter(subsection__in=subsections)
    return qs.order_by("subsection", "reg_number")


def states_on(ids: list[int], day: date) -> dict[int, dict]:
    result = {}
    for chunk in _chunks(ids):
        rows = (PropertyVersion.objects.filter(object_id__in=chunk, valid_from__lte=day).exclude(valid_to__lte=day)
                .order_by("object_id", "-valid_from", "-pk").values_list("object_id", "data"))
        for oid, data in rows:
            result.setdefault(oid, data)
    return result


def values_on(ids: list[int], day: date) -> dict[int, dict]:
    result: dict[int, dict] = {}
    for chunk in _chunks(ids):
        rows = (PropertyValue.objects.filter(object_id__in=chunk, date__lte=day)
                .order_by("object_id", "kind", "-date", "-pk").values_list("object_id", "kind", "amount"))
        for oid, kind, amount in rows:
            result.setdefault(oid, {}).setdefault(kind, amount)
    return result


def _active(qs, day: date):
    return qs.filter(date_from__lte=day).exclude(date_to__lte=day)


def rights_on(ids: list[int], day: date) -> dict[int, list]:
    result = defaultdict(list)
    for chunk in _chunks(ids):
        for r in _active(PropertyRight.objects.filter(object_id__in=chunk), day).select_related("holder").order_by("pk"):
            result[r.object_id].append(r)
    return result


def encumbrances_on(ids: list[int], day: date) -> dict[int, list]:
    result = defaultdict(list)
    for chunk in _chunks(ids):
        qs = _active(PropertyEncumbrance.objects.filter(object_id__in=chunk), day).select_related("beneficiary").order_by("pk")
        for e in qs:
            result[e.object_id].append(e)
    return result


def _dec(value):
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except ArithmeticError:
        return None


def _rights_text(rights) -> str:
    return "; ".join(f"{r.holder.short_name or r.holder.name} — {r.get_kind_display()}" for r in rights)


def _enc_text(encs) -> str:
    return "; ".join(
        f"{e.get_kind_display()}{f' ({e.beneficiary.short_name or e.beneficiary.name})' if e.beneficiary_id else ''}"
        + (f" по {e.date_to:%d.%m.%Y}" if e.date_to else "")
        for e in encs
    )


def _subsection_attrs(subsection: str):
    seen, out = set(), []
    for kind in PropertyObject.Kind.values:
        if subsection_for(kind) != subsection:
            continue
        for attr in kind_attrs(kind):
            if attr.code not in seen:
                seen.add(attr.code)
                out.append(attr)
    return out


def _sum(rows, index):
    return sum((r[index] for r in rows if isinstance(r[index], (Decimal, int)) and r[index] != ""), ZERO)


def _objects_table(subsystem, day: date, *, subsections, title: str, treasury_only: bool = False,
                   with_attrs: bool = True) -> Table:
    objs = list(objects_on(subsystem, day, subsections).only(
        "pk", "reg_number", "kind", "subsection", "included_at"))
    ids = [o.pk for o in objs]
    states, values = states_on(ids, day), values_on(ids, day)
    rights, encs = rights_on(ids, day), encumbrances_on(ids, day)
    attrs = _subsection_attrs(subsections[0]) if with_attrs and subsections and len(subsections) == 1 else []
    real_estate = not subsections or any(s.startswith("1.") for s in subsections)
    columns = [Col("№ п/п", "int"), Col("Реестровый номер"), Col("Вид объекта"), Col("Наименование"), Col("Адрес (местоположение)")]
    if real_estate:
        columns += [Col("Кадастровый номер"), Col("Площадь, кв. м", "number")]
    columns += [Col(a.label) for a in attrs]
    columns += [
        Col("Балансовая стоимость, руб.", "money"), Col("Остаточная стоимость, руб.", "money"),
        Col("Кадастровая стоимость, руб.", "money"), Col("Правообладатель, вид права"), Col("Ограничения (обременения)"),
        Col("Дата включения в реестр", "date"),
    ]
    rows = []
    for obj in objs:
        state = states.get(obj.pk)
        if state is None or (treasury_only and not state.get("in_treasury")):
            continue
        v = values.get(obj.pk, {})
        holder = _rights_text(rights.get(obj.pk, [])) or ("Казна муниципального образования" if state.get("in_treasury") else "")
        row = [len(rows) + 1, obj.reg_number, obj.get_kind_display(), state.get("name", ""), state.get("address", "")]
        if real_estate:
            row += [state.get("cadastral_number", ""), _dec(state.get("area"))]
        row += [attr_display(obj.kind, a.code, state.get(f"attrs.{a.code}")) if state.get(f"attrs.{a.code}") not in (None, "") else ""
                for a in attrs]
        row += [v.get(V.BALANCE), v.get(V.RESIDUAL), v.get(V.CADASTRAL), holder, _enc_text(encs.get(obj.pk, [])),
                obj.included_at]
        rows.append(row)
    n = len(columns)
    totals = [""] * n
    totals[1] = f"Итого объектов: {len(rows)}"
    for i in (n - 6, n - 5, n - 4):
        totals[i] = _sum(rows, i)
    return Table(title, columns, rows, totals, f"По состоянию на {day:%d.%m.%Y}")


# --- Построители форм ------------------------------------------------------------------------

def build_registry(subsystem, p) -> Table:
    sub = p["subsection"]
    title = f"Реестр муниципального имущества. Подраздел {sub}. {SUBSECTIONS[sub]}" if sub else "Реестр муниципального имущества"
    return _objects_table(subsystem, p["on_date"], subsections=[sub] if sub else None, title=title)


TREASURY_SUBSECTIONS = {
    "land": ["1.1"],
    "realty": ["1.2", "1.3", "1.4"],
    "movable": ["2.1", "2.2", "2.3", "2.4"],
}


def build_treasury(subsystem, p) -> Table:
    scope = p["scope"]
    title = "Перечень: " + dict(TREASURY_CHOICES)[scope].lower()
    return _objects_table(subsystem, p["on_date"], subsections=TREASURY_SUBSECTIONS[scope], title=title,
                          treasury_only=True, with_attrs=False)


def build_treasury_value(subsystem, p) -> Table:
    day = p["on_date"]
    objs = list(objects_on(subsystem, day).values_list("pk", "subsection"))
    states, values = states_on([o[0] for o in objs], day), values_on([o[0] for o in objs], day)
    acc = {code: [0, ZERO, ZERO, ZERO] for code in SUBSECTIONS}
    for oid, sub in objs:
        if not (states.get(oid) or {}).get("in_treasury"):
            continue
        v = values.get(oid, {})
        a = acc.setdefault(sub, [0, ZERO, ZERO, ZERO])
        a[0] += 1
        a[1] += v.get(V.BALANCE) or ZERO
        a[2] += v.get(V.RESIDUAL) or ZERO
        a[3] += v.get(V.CADASTRAL) or ZERO
    rows = [[f"{code}. {SUBSECTIONS.get(code, code)}", *a] for code, a in acc.items()]
    totals = ["Итого имущество казны", sum(r[1] for r in rows), *(sum((r[i] for r in rows), ZERO) for i in (2, 3, 4))]
    columns = [Col("Подраздел реестра"), Col("Объектов", "int"), Col("Балансовая стоимость, руб.", "money"),
               Col("Остаточная стоимость, руб.", "money"), Col("Кадастровая стоимость, руб.", "money")]
    return Table("Справка о стоимости имущества казны", columns, rows, totals, f"По состоянию на {day:%d.%m.%Y}")


SUBJECT_FILTERS = {
    "institutions": ("Перечень муниципальных учреждений", Q(legal_form__in=["mku", "mbu", "mau"])),
    "enterprises": ("Перечень муниципальных унитарных предприятий", Q(legal_form="mup")),
}


def build_subjects(subsystem, p) -> Table:
    day, scope = p["on_date"], p["scope"]
    rights = list(_active(PropertyRight.objects.filter(object__subsystem=subsystem), day).values_list("holder_id", "object_id"))
    by_holder = defaultdict(set)
    for holder_id, object_id in rights:
        by_holder[holder_id].add(object_id)
    qs = PropertySubject.objects.filter(subsystem=subsystem)
    if scope == "holders":
        title = "Реестр правообладателей"
        qs = qs.filter(Q(is_balance_holder=True) | Q(pk__in=list(by_holder)))
    else:
        title, cond = SUBJECT_FILTERS[scope]
        qs = qs.filter(cond)
    values = values_on(sorted({oid for ids in by_holder.values() for oid in ids}), day)
    columns = [Col("№ п/п", "int"), Col("Полное наименование"), Col("Организационно-правовая форма"), Col("ИНН"), Col("КПП"),
               Col("ОГРН"), Col("Адрес (место нахождения)"), Col("Объектов на праве", "int"),
               Col("Балансовая стоимость объектов, руб.", "money"), Col("Доступ в кабинет"), Col("Действует")]
    rows = []
    for s in qs.order_by("name"):
        ids = by_holder.get(s.pk, set())
        balance = sum(((values.get(oid) or {}).get(V.BALANCE) or ZERO for oid in ids), ZERO)
        rows.append([len(rows) + 1, s.name, s.get_legal_form_display() if s.legal_form else "", s.inn, s.kpp, s.ogrn,
                     s.legal_address, len(ids), balance, "да" if s.organization_id else "", "да" if s.is_active else "нет"])
    totals = ["", f"Итого: {len(rows)}", "", "", "", "", "", sum(r[7] for r in rows), _sum(rows, 8), "", ""]
    return Table(title, columns, rows, totals, f"По состоянию на {day:%d.%m.%Y}")


def build_objects_summary(subsystem, p) -> Table:
    day = p["on_date"]
    year_start = day.replace(month=1, day=1)
    base = PropertyObject.objects.filter(subsystem=subsystem)
    objs = list(objects_on(subsystem, day).values_list("pk", "subsection"))
    ids = [o[0] for o in objs]
    states, values = states_on(ids, day), values_on(ids, day)
    with_rights = {oid for oid, lst in rights_on(ids, day).items() if lst}
    with_enc = {oid for oid, lst in encumbrances_on(ids, day).items() if lst}
    included = dict(base.filter(included_at__gte=year_start, included_at__lte=day).order_by()
                    .values_list("subsection").annotate(n=Count("pk")))
    excluded = dict(base.filter(excluded_at__gte=year_start, excluded_at__lte=day).order_by()
                    .values_list("subsection").annotate(n=Count("pk")))
    acc = {code: [0, 0, 0, 0, ZERO, ZERO] for code in SUBSECTIONS}
    for oid, sub in objs:
        a = acc.setdefault(sub, [0, 0, 0, 0, ZERO, ZERO])
        a[0] += 1
        a[1] += int(bool((states.get(oid) or {}).get("in_treasury")))
        a[2] += int(oid in with_rights)
        a[3] += int(oid in with_enc)
        a[4] += (values.get(oid) or {}).get(V.BALANCE) or ZERO
        a[5] += (values.get(oid) or {}).get(V.RESIDUAL) or ZERO
    rows = [[f"{code}. {SUBSECTIONS.get(code, code)}", a[0], a[1], a[2], a[3], included.get(code, 0), excluded.get(code, 0),
             a[4], a[5]] for code, a in acc.items()]
    totals = ["Итого", *(sum(r[i] for r in rows) for i in range(1, 7)), _sum(rows, 7), _sum(rows, 8)]
    columns = [Col("Подраздел реестра"), Col("В реестре", "int"), Col("В казне", "int"), Col("Закреплено за правообладателями", "int"),
               Col("С обременениями", "int"), Col(f"Включено с {year_start:%d.%m.%Y}", "int"),
               Col(f"Исключено с {year_start:%d.%m.%Y}", "int"), Col("Балансовая стоимость, руб.", "money"),
               Col("Остаточная стоимость, руб.", "money")]
    return Table("Сводный отчёт по объектам реестра", columns, rows, totals, f"По состоянию на {day:%d.%m.%Y}")


def _contracts(subsystem, group: str):
    qs = LeaseContract.objects.filter(subsystem=subsystem)
    if group in st.GROUPS:
        qs = qs.filter(kind__in=st.GROUPS[group][1])
    return qs


def contracts_on(subsystem, day: date, group: str = ""):
    return (_contracts(subsystem, group).exclude(status=LeaseContract.Status.DRAFT).filter(date_from__lte=day)
            .filter(Q(terminated_at__isnull=True) | Q(terminated_at__gt=day))
            .filter(Q(date_to__isnull=True) | Q(date_to__gte=day)))


def _annual(contract, day: date):
    from delayu.services.property_accrual import AccrualError, annual_amount
    from delayu.services.property_formula import FormulaError

    total, ok = ZERO, False
    for ob in contract.obligations.all():
        if ob.kind != FinancialObligation.Kind.RENT or ob.date_from > day or (ob.date_to and ob.date_to < day):
            continue
        try:
            amount, _ = annual_amount(ob, day)
        except (AccrualError, FormulaError, ArithmeticError, KeyError):
            continue
        total += amount
        ok = True
    return q2(total) if ok else None


def build_contracts(subsystem, p) -> Table:
    from delayu.services.property_debt import contract_balance

    day = p["on_date"]
    qs = (contracts_on(subsystem, day, p["group"]).select_related("tenant")
          .prefetch_related("obligations", "items__object").order_by("kind", "number"))
    columns = [Col("№ п/п", "int"), Col("Номер договора"), Col("Дата заключения", "date"), Col("Вид договора"),
               Col("Арендатор (пользователь)"), Col("ИНН"), Col("Срок с", "date"), Col("Срок по", "date"),
               Col("Объекты (реестровые номера)"), Col("Годовой размер платы, руб.", "money"),
               Col("Задолженность (+) / переплата (−), руб.", "money"), Col("Пени к оплате, руб.", "money")]
    rows = []
    for c in qs:
        balance = contract_balance(c, day)
        rows.append([len(rows) + 1, c.number, c.signed_at, c.get_kind_display(), c.tenant.name, c.tenant.inn, c.date_from,
                     c.end_date(), ", ".join(i.object.reg_number for i in c.items.all()), _annual(c, day),
                     balance["debt"], balance["penalty_debt"]])
    totals = ["", f"Итого договоров: {len(rows)}", "", "", "", "", "", "", "", _sum(rows, 9), _sum(rows, 10), _sum(rows, 11)]
    return Table("Перечень договоров на дату", columns, rows, totals, f"По состоянию на {day:%d.%m.%Y}")


def build_debts(subsystem, p) -> Table:
    data = st.debt_report(subsystem, p["on_date"], group=p["group"])
    columns = [Col("№ п/п", "int"), Col("Договор"), Col("Вид договора"), Col("Контрагент"), Col("ИНН"),
               Col("Начислено, руб.", "money"), Col("Оплачено, руб.", "money"),
               Col("Долг (+) / переплата (−), руб.", "money"), Col("Пени к оплате, руб.", "money")]
    rows = [[i, r["contract"].number, r["contract"].get_kind_display(), r["contract"].tenant.name, r["contract"].tenant.inn,
             r["accrued"], r["paid"], r["debt"], r["penalty_debt"]] for i, r in enumerate(data["rows"], 1)]
    totals = ["", "Итого", "", "", "", _sum(rows, 5), _sum(rows, 6), _sum(rows, 7), _sum(rows, 8)]
    group = dict(GROUP_CHOICES).get(p["group"], "")
    title = "Задолженность по договорам" + (f": {group.lower()}" if p["group"] else "")
    notes = [f"Дебиторская задолженность: {_cell_text(data['receivable'], 'money')} руб.",
             f"Кредиторская задолженность (переплата): {_cell_text(data['payable'], 'money')} руб."]
    return Table(title, columns, rows, totals, f"По состоянию на {p['on_date']:%d.%m.%Y}", notes)


def build_receivables(subsystem, p) -> Table:
    data = st.debt_report(subsystem, p["on_date"])
    columns = [Col("Вид договоров"), Col("Должников", "int"), Col("Дебиторская задолженность, руб.", "money"),
               Col("Кредиторская задолженность (переплата), руб.", "money"), Col("Пени к оплате, руб.", "money")]
    rows = [[g["label"], g["count"], g["debt"], g["overpaid"], g["penalty"]] for g in data["groups"]]
    totals = ["Итого", sum(r[1] for r in rows), _sum(rows, 2), _sum(rows, 3), _sum(rows, 4)]
    return Table("Сведения о дебиторской и кредиторской задолженности", columns, rows, totals,
                 f"По состоянию на {p['on_date']:%d.%m.%Y}")


def build_osv(subsystem, p) -> Table:
    data = st.osv(subsystem, p["start"], p["end"], group=p["group"])
    columns = [Col("Договор"), Col("Контрагент"), Col("ИНН"), Col("КБК"), Col("Сальдо на начало, руб.", "money"),
               Col("Начислено, руб.", "money"), Col("Оплачено, руб.", "money"), Col("Сальдо на конец, руб.", "money"),
               Col("Пени на начало, руб.", "money"), Col("Пени начислено, руб.", "money"), Col("Пени оплачено, руб.", "money"),
               Col("Пени на конец, руб.", "money")]
    keys = ("open_debt", "accrued", "paid", "close_debt", "open_pen", "pen_accrued", "pen_paid", "close_pen")
    rows = [[r["contract"].number, r["contract"].tenant.name, r["contract"].tenant.inn, r["kbk"], *(r[k] for k in keys)]
            for r in data["rows"]]
    totals = ["Итого", "", "", "", *(data["totals"].get(k, ZERO) for k in keys)]
    group = dict(GROUP_CHOICES).get(p["group"], "")
    title = "Анализ начислений и задолженности" + (f": {group.lower()}" if p["group"] else "")
    return Table(title, columns, rows, totals, f"За период с {p['start']:%d.%m.%Y} по {p['end']:%d.%m.%Y}")


def build_claims(subsystem, p) -> Table:
    qs = (Claim.objects.filter(subsystem=subsystem, date__gte=p["start"], date__lte=p["end"])
          .select_related("contract", "tenant").order_by("date", "number"))
    if p["group"] in st.GROUPS:
        qs = qs.filter(contract__kind__in=st.GROUPS[p["group"]][1])
    columns = [Col("№ п/п", "int"), Col("Номер претензии"), Col("Дата", "date"), Col("Договор"), Col("Должник"), Col("ИНН"),
               Col("Основной долг, руб.", "money"), Col("Пени, руб.", "money"), Col("Исполнить до", "date"),
               Col("Статус"), Col("Оплачено после претензии, руб.", "money")]
    rows = [[i, c.number, c.date, c.contract.number, c.tenant.name, c.tenant.inn, c.debt, c.penalty, c.due_date,
             c.get_status_display(), c.paid_after] for i, c in enumerate(qs, 1)]
    totals = ["", f"Итого: {len(rows)}", "", "", "", "", _sum(rows, 6), _sum(rows, 7), "", "", _sum(rows, 10)]
    group = dict(GROUP_CHOICES).get(p["group"], "")
    title = "Реестр претензий" + (f": {group.lower()}" if p["group"] else "")
    return Table(title, columns, rows, totals, f"За период с {p['start']:%d.%m.%Y} по {p['end']:%d.%m.%Y}")


def subject_gaps(subject: PropertySubject) -> list[str]:
    """Реквизиты плательщика, без которых начисление не передать в ГИС ГМП."""
    K = PropertySubject.Kind
    gaps = []
    inn = subject.inn or ""
    if subject.kind == K.LEGAL:
        if len(inn) != 10:
            gaps.append("ИНН (10 знаков)")
        if len(subject.kpp or "") != 9:
            gaps.append("КПП")
    elif subject.kind == K.ENTREPRENEUR:
        if len(inn) != 12:
            gaps.append("ИНН (12 знаков)")
        if not subject.ogrn:
            gaps.append("ОГРНИП")
    elif subject.kind == K.PERSON:
        if not (len(inn) == 12 or subject.snils or subject.identity_document):
            gaps.append("ИНН, СНИЛС или документ, удостоверяющий личность")
    elif subject.kind == K.PUBLIC and len(inn) != 10:
        gaps.append("ИНН (10 знаков)")
    if not subject.name:
        gaps.append("Наименование / ФИО")
    return gaps


def build_gisgmp_gaps(subsystem, p) -> Table:
    day = p["on_date"]
    contracts = (contracts_on(subsystem, day).select_related("tenant").prefetch_related("obligations")
                 .order_by("tenant__name", "number"))
    by_tenant: dict[int, dict] = {}
    for c in contracts:
        entry = by_tenant.setdefault(c.tenant_id, {"subject": c.tenant, "contracts": [], "obligation_gaps": set()})
        entry["contracts"].append(c.number)
        for ob in c.obligations.all():
            if not ob.kbk:
                entry["obligation_gaps"].add(f"КБК в финобязательстве договора {c.number}")
            if not ob.oktmo:
                entry["obligation_gaps"].add(f"ОКТМО в финобязательстве договора {c.number}")
    columns = [Col("№ п/п", "int"), Col("Контрагент"), Col("Вид"), Col("ИНН"), Col("Договоры"), Col("Не заполнено")]
    rows = []
    for entry in by_tenant.values():
        s = entry["subject"]
        gaps = subject_gaps(s) + sorted(entry["obligation_gaps"])
        if gaps:
            rows.append([len(rows) + 1, s.name, s.get_kind_display(), s.inn, ", ".join(entry["contracts"]), "; ".join(gaps)])
    return Table("Контрагенты с неполными реквизитами для ГИС ГМП", columns, rows, None,
                 f"Действующие договоры на {day:%d.%m.%Y}")


def build_no_obligations(subsystem, p) -> Table:
    qs = (contracts_on(subsystem, p["on_date"]).filter(obligations__isnull=True).select_related("tenant")
          .order_by("kind", "number"))
    columns = [Col("№ п/п", "int"), Col("Номер договора"), Col("Дата заключения", "date"), Col("Вид договора"),
               Col("Контрагент"), Col("ИНН"), Col("Статус"), Col("Срок с", "date"), Col("Срок по", "date")]
    rows = [[i, c.number, c.signed_at, c.get_kind_display(), c.tenant.name, c.tenant.inn, c.get_status_display(), c.date_from,
             c.date_to] for i, c in enumerate(qs, 1)]
    return Table("Договоры без финансовых обязательств", columns, rows, None,
                 f"Действующие договоры на {p['on_date']:%d.%m.%Y}")


# --- Уведомления об изменении размера платы ------------------------------------------------------

def rent_changes(subsystem, start: date, end: date) -> list[dict]:
    """Изменения годового размера платы (индексация, дополнительные соглашения) с датой начала в периоде."""
    from delayu.services.property_accrual import AccrualError, annual_amount
    from delayu.services.property_formula import FormulaError

    terms = (ObligationTerms.objects.filter(obligation__contract__subsystem=subsystem, valid_from__gte=start,
                                            valid_from__lte=end)
             .select_related("obligation__contract__tenant", "obligation__method", "agreement", "indexation")
             .order_by("obligation__contract__number", "valid_from", "pk"))
    grouped: dict[tuple, dict] = {}
    for t in terms:
        ob = t.obligation
        if not ob.terms.filter(valid_from__lt=t.valid_from).exists():
            continue
        try:
            old, _ = annual_amount(ob, t.valid_from - timedelta(days=1))
            new, _ = annual_amount(ob, t.valid_from)
        except (AccrualError, FormulaError, ArithmeticError, KeyError):
            continue
        old, new = q2(old), q2(new)
        if old == new:
            continue
        key = (ob.contract_id, t.valid_from)
        entry = grouped.setdefault(key, {"contract": ob.contract, "effective_from": t.valid_from, "rows": [], "reasons": []})
        entry["rows"].append({"kind": ob.get_kind_display(), "old": old, "new": new, "delta": new - old})
        reason = t.note or (f"дополнительное соглашение № {t.agreement.number}" if t.agreement_id else "")
        if reason and reason not in entry["reasons"]:
            entry["reasons"].append(reason)
    return list(grouped.values())


def rent_notice_context(change: dict) -> dict:
    c = change["contract"]
    tenant = c.tenant
    return {
        "tenant": {"name": tenant.name, "inn": tenant.inn, "address": tenant.postal_address or tenant.legal_address},
        "contract": {"number": c.number, "signed_at": c.signed_at, "kind": c.get_kind_display()},
        "effective_from": change["effective_from"], "reason": "; ".join(change["reasons"]),
        "rows": change["rows"], "total_new": sum((r["new"] for r in change["rows"]), ZERO),
        "today": timezone.localdate(),
    }


def rent_notice_docx(subsystem, change: dict) -> bytes:
    from delayu.services.property_templates import render

    return render(subsystem, "property_rent_notice", rent_notice_context(change))


def build_rent_notices(subsystem, p) -> Table:
    changes = rent_changes(subsystem, p["start"], p["end"])
    columns = [Col("№ п/п", "int"), Col("Договор"), Col("Арендатор"), Col("ИНН"), Col("Изменение с", "date"),
               Col("Было, руб. в год", "money"), Col("Стало, руб. в год", "money"), Col("Изменение, руб.", "money"),
               Col("Основание")]
    rows = []
    for ch in changes:
        c = ch["contract"]
        old = sum((r["old"] for r in ch["rows"]), ZERO)
        new = sum((r["new"] for r in ch["rows"]), ZERO)
        rows.append([len(rows) + 1, c.number, c.tenant.name, c.tenant.inn, ch["effective_from"], old, new, new - old,
                     "; ".join(ch["reasons"])])
    return Table("Уведомления об изменении размера платы", columns, rows, None,
                 f"Изменения с {p['start']:%d.%m.%Y} по {p['end']:%d.%m.%Y}")


def rent_notices_zip(subsystem, p) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for ch in rent_changes(subsystem, p["start"], p["end"]):
            name = f"Уведомление_{ch['contract'].number}_{ch['effective_from']:%Y%m%d}.docx"
            zf.writestr(name.replace("/", "-").replace("\\", "-"), rent_notice_docx(subsystem, ch))
    return buf.getvalue()


# --- Аналитика: ЕГРН, доходность, качество данных ------------------------------------------------

EGRN_SCOPES = (("all", "Все объекты с кадастровым номером"), ("problems", "Только расхождения и без выписки"))


def build_egrn_check(subsystem, p) -> Table:
    from delayu.services.property_analytics import egrn_state, egrn_summary

    rows_all = egrn_state(subsystem)
    summary = egrn_summary(rows_all)
    rows_src = rows_all if p["scope"] == "all" else [r for r in rows_all if r["level"] != "success"]
    columns = [Col("№ п/п", "int"), Col("Реестровый номер"), Col("Наименование"), Col("Кадастровый номер"),
               Col("Выписка от", "date"), Col("Состояние"), Col("Площадь"), Col("Права"), Col("Кадастровая стоимость"),
               Col("Прочее")]
    rows = [[i, r["object"].reg_number, r["object"].name, r["object"].cadastral_number, r["answered"], r["state"],
             r["area"], r["rights"], r["cadastral_value"], r["other"]] for i, r in enumerate(rows_src, 1)]
    notes = [(f"Объектов с кадастровым номером: {summary['total']}; совпадает с ЕГРН: {summary['match']}; "
              f"с расхождениями: {summary['diff']}; выписка не запрашивалась: {summary['missing']}; "
              f"выписка старше года: {summary['stale']}."),
             ("Выписки по объектам без выписки и с выпиской старше года запрашиваются ночью порциями; срочно — "
              "из реестра: отметить объекты → «Запросить выписку ЕГРН».")]
    return Table("Сверка реестра с ЕГРН", columns, rows, None, f"По последней выписке на {timezone.localdate():%d.%m.%Y}",
                 notes)


def build_vacant(subsystem, p) -> Table:
    from delayu.services.property_analytics import yield_analysis

    data = yield_analysis(subsystem, p["on_date"])
    columns = [Col("№ п/п", "int"), Col("Реестровый номер"), Col("Наименование"), Col("Вид"), Col("Адрес"),
               Col("Площадь, кв. м", "number"), Col("Медиана платы за кв. м в год", "money"),
               Col("Недополучено в год, руб.", "money")]
    rows = [[i, r.object.reg_number, r.object.name, r.object.get_kind_display(), r.object.address, r.area or None,
             r.median, r.lost] for i, r in enumerate(data["vacant"], 1)]
    notes = ["Свободный объект — недвижимость казны без действующего договора аренды или пользования.",
             ("Недополученный доход — площадь × медиана годовой платы за кв. м по действующим договорам того же вида "
              "объекта. Это ориентир для планирования торгов, а не рыночная оценка (135-ФЗ).")]
    notes += [f"Медиана, {k}: {v} руб. за кв. м в год ({data['samples'][k]} дог.)" for k, v in data["medians"].items()]
    return Table("Свободные объекты казны и недополученный доход", columns, rows,
                 ["Итого", "", "", "", "", None, None, data["vacant_lost"]], f"На {p['on_date']:%d.%m.%Y}", notes)


def build_below_market(subsystem, p) -> Table:
    from delayu.services.property_analytics import BELOW_SHARE, yield_analysis

    data = yield_analysis(subsystem, p["on_date"])
    columns = [Col("№ п/п", "int"), Col("Договор"), Col("Арендатор"), Col("Объект"), Col("Площадь, кв. м", "number"),
               Col("Плата за кв. м в год", "money"), Col("Медиана вида", "money"), Col("Разница в год, руб.", "money")]
    rows = [[i, r.contract.number, r.contract.tenant.name, f"{r.object.reg_number} {r.object.name}", r.area, r.rate,
             r.median, r.lost] for i, r in enumerate(data["below"], 1)]
    share = int((1 - BELOW_SHARE) * 100)
    notes = [(f"В перечень попадают договоры со ставкой ниже медианы своего вида объекта на {share} % и больше "
              "(вид объекта — не менее двух договоров для сравнения)."),
             ("Низкая ставка бывает обоснованной (льгота МСП, социальная аренда, понижающий коэффициент методики) — "
              "проверьте основание в карточке договора.")]
    return Table("Договоры со ставкой ниже медианы", columns, rows,
                 ["Итого", "", "", "", None, None, None, data["below_lost"]], f"На {p['on_date']:%d.%m.%Y}", notes)


def _quality_choices():
    from delayu.services.property_quality import CHECKS

    return (("", "Все проверки"), *((code, label) for code, (label, _) in CHECKS.items()))


def build_data_quality(subsystem, p) -> Table:
    from delayu.services.property_quality import check, summary

    issues = check(subsystem)
    selected = [i for i in issues if not p["check"] or i.check == p["check"]]
    columns = [Col("№ п/п", "int"), Col("Проверка"), Col("Запись"), Col("Значение"), Col("Что сделать")]
    rows = [[n, i.label, i.title, i.value, i.hint] for n, i in enumerate(selected, 1)]
    notes = [f"{s['label']}: {s['count']}" for s in summary(issues) if s["count"]] or ["Замечаний нет."]
    return Table("Качество данных реестра", columns, rows, None, f"Проверено {timezone.localdate():%d.%m.%Y}", notes)


# --- Каталог ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Report:
    code: str
    title: str
    module: str
    params: tuple[Param, ...]
    build: Callable
    documents: Callable | None = None
    documents_label: str = ""
    description: str = ""


REPORTS = {r.code: r for r in (
    Report("registry", "Реестр муниципального имущества по подразделу", "P01",
           (Param("subsection", "Подраздел реестра", "choice", "", SUBSECTION_CHOICES), ON_DATE), build_registry,
           description="Сведения реестра на дату по версиям объекта: стоимость, правообладатель, обременения."),
    Report("treasury", "Перечень имущества казны", "P01",
           (Param("scope", "Состав перечня", "choice", "land", TREASURY_CHOICES), ON_DATE), build_treasury),
    Report("treasury_value", "Справка о стоимости имущества казны", "P01", (ON_DATE,), build_treasury_value),
    Report("subjects", "Реестр правообладателей, перечни учреждений и предприятий", "P02",
           (Param("scope", "Состав", "choice", "holders", SUBJECT_CHOICES), ON_DATE), build_subjects),
    Report("objects_summary", "Сводный отчёт по объектам", "P01", (ON_DATE,), build_objects_summary),
    Report("contracts", "Перечень договоров на дату", "P03", (GROUP, ON_DATE), build_contracts,
           description="Действующие на дату договоры с годовым размером платы и задолженностью."),
    Report("debts", "Задолженность по договорам на дату", "P05", (GROUP, ON_DATE), build_debts),
    Report("receivables", "Сведения о дебиторской и кредиторской задолженности", "P05", (ON_DATE,), build_receivables),
    Report("osv", "Анализ начислений и задолженности", "P05", (GROUP, START, END), build_osv),
    Report("claims", "Реестр претензий", "P06", (GROUP, START, END), build_claims),
    Report("rent_notices", "Уведомления об изменении размера платы", "P04",
           (Param("start", "Изменения с", default="month_start"), END), build_rent_notices, rent_notices_zip,
           "Уведомления арендаторам (ZIP, DOCX)",
           "Изменения годовой платы после индексации или дополнительного соглашения; уведомление по шаблону P12."),
    Report("gisgmp_gaps", "Контрагенты с неполными реквизитами ГИС ГМП", "P05", (ON_DATE,), build_gisgmp_gaps),
    Report("no_obligations", "Договоры без финансовых обязательств", "P03", (ON_DATE,), build_no_obligations),
    Report("egrn_check", "Сверка реестра с ЕГРН", "P01", (Param("scope", "Состав", "choice", "problems", EGRN_SCOPES),),
           build_egrn_check, description="Площадь, права и кадастровая стоимость в карточке против последней выписки ЕГРН."),
    Report("vacant", "Свободные объекты казны и недополученный доход", "P01", (ON_DATE,), build_vacant,
           description="Недвижимость казны без действующего договора и оценка недополученной платы в год."),
    Report("below_market", "Договоры со ставкой ниже медианы", "P03", (ON_DATE,), build_below_market,
           description="Договоры, где плата за кв. м заметно ниже, чем по объектам того же вида."),
    Report("data_quality", "Качество данных реестра", "P11", (Param("check", "Проверка", "choice", "", _quality_choices()),),
           build_data_quality, description="Ошибки ИНН, дубли субъектов и кадастровых номеров, адреса без ГАР, пробелы карточек."),
)}


@dataclass(frozen=True)
class Form:
    """Строка каталога: форма альбома и способ её получения."""

    title: str
    report: str = ""
    preset: tuple = ()
    url: str = ""
    url_args: tuple = ()
    query: str = ""
    module: str = ""
    note: str = ""
    deferred: str = ""


def _reg(sub, title):
    return Form(title, "registry", (("subsection", sub),))


DMS_SAMPLE = "по образцу ДМСиГЗ — будет подключена после получения формы"

CATALOG: list[tuple[str, list[Form]]] = [
    ("Выписки", [
        Form("Выписка из реестра (по любому виду объекта, в т. ч. групповая)", url="property-registry", module="P01",
             note="Отметьте объекты в реестре или откройте карточку объекта → «Выписка»"),
        Form("Справка о стоимости имущества казны", "treasury_value"),
    ]),
    ("Реестры", [
        _reg("1.1", "Реестр земельных участков"),
        _reg("1.2", "Реестр зданий, сооружений, ОНС"),
        _reg("1.3", "Реестр помещений и машино-мест"),
        _reg("1.4", "Реестр судов"),
        _reg("2.1", "Реестр акций"),
        _reg("2.2", "Реестр долей в уставных капиталах"),
        _reg("2.3", "Реестр движимого имущества"),
        _reg("2.4", "Реестр долей в праве общей долевой собственности"),
        Form("Реестр правообладателей", "subjects", (("scope", "holders"),)),
    ]),
    ("Перечни", [
        Form("Перечень объектов недвижимости казны (кроме ЗУ)", "treasury", (("scope", "realty"),)),
        Form("Перечень земельных участков казны", "treasury", (("scope", "land"),)),
        Form("Перечень движимого имущества казны", "treasury", (("scope", "movable"),)),
        Form("Перечень муниципальных учреждений", "subjects", (("scope", "institutions"),)),
        Form("Перечень муниципальных унитарных предприятий", "subjects", (("scope", "enterprises"),)),
        Form("Перечень земельных участков в реестре", "registry", (("subsection", "1.1"),)),
        Form("Перечень объектов капитального строительства в реестре", "registry", (("subsection", "1.2"),)),
        Form("Перечень движимого имущества в реестре", "registry", (("subsection", "2.3"),)),
    ]),
    ("Финансы", [
        Form("Задолженность по аренде земельных участков на дату", "debts", (("group", "land"),)),
        Form("Задолженность по аренде имущества на дату", "debts", (("group", "property"),)),
        Form("Перечень договоров аренды на дату", "contracts"),
        Form("Квитанция на оплату с QR-кодом", url="property-contracts", module="P03",
             note="Карточка договора → «Квитанция» (PDF)"),
        Form("Платёжное поручение на возврат", url="property-refunds", module="P05",
             note="Возвраты → заявка → «Платёжное поручение» (DOCX)"),
        Form("Запрос на выявление принадлежности платежа", url="property-payments", query="status=unallocated",
             module="P05", note="Карточка неразнесённого платежа → «Запрос плательщику» (DOCX)"),
        Form("Заявка на возврат", url="property-refunds", module="P05", note="Возвраты → заявка → «Заявка на возврат» (DOCX)"),
        Form("Полный свод по финансовому обязательству", url="property-contracts", module="P03",
             note="Карточка договора → «Выписка по договору» (XLSX)"),
        Form("Акт сверки взаимных расчётов", url="property-contracts", module="P03",
             note="Карточка договора → «Акт сверки» (DOCX)"),
        Form("Дебиторская задолженность по аренде ЗУ", "debts", (("group", "land"),)),
        Form("Дебиторская задолженность по НТО", "debts", (("group", "nto"),)),
        Form("Дебиторская задолженность по аренде имущества", "debts", (("group", "property"),)),
        Form("Уведомление об изменении арендной платы", "rent_notices"),
        Form("Анализ начислений и задолженности по земельным участкам", "osv", (("group", "land"),)),
        Form("Сведения о дебиторской и кредиторской задолженности", "receivables"),
        Form("Оборотно-сальдовая ведомость", url="property-osv", module="P05"),
    ]),
    ("Претензии", [
        Form("Претензия по аренде имущества", "claims", (("group", "property"),),
             note="Сама претензия формируется в разделе «Претензии» (DOCX)"),
        Form("Претензия по аренде земельных участков", "claims", (("group", "land"),),
             note="Сама претензия формируется в разделе «Претензии» (DOCX)"),
    ]),
    ("Договоры", [
        Form("Договор аренды земельного участка", deferred=DMS_SAMPLE),
        Form("Соглашение о сервитуте", deferred=DMS_SAMPLE),
        Form("Соглашение о расторжении договора аренды ЗУ", deferred=DMS_SAMPLE),
        Form("Договор безвозмездного пользования ЗУ", deferred=DMS_SAMPLE),
        Form("Договор купли-продажи земельного участка", deferred=DMS_SAMPLE),
        Form("Договор аренды имущества", deferred=DMS_SAMPLE),
        Form("Договор безвозмездного пользования имуществом", deferred=DMS_SAMPLE),
    ]),
    ("Ранее учтённые объекты (518-ФЗ)", [
        Form("Сводный отчёт", url="property-prev-list", module="P01", note="Кнопка «Сводный отчёт» (DOCX)"),
        Form("Проект решения о выявлении правообладателя", url="property-prev-list", module="P01",
             note="Карточка дела → «Документы»"),
        Form("Сопроводительное письмо в Росреестр", url="property-prev-list", module="P01",
             note="Карточка дела → «Документы»"),
        Form("Карточка дела", url="property-prev-list", module="P01", note="Карточка дела с историей этапов"),
    ]),
    ("Сервисные", [
        Form("Сводный отчёт по объектам", "objects_summary"),
        Form("Сверка конвертации (договоры, реестр, финобязательства)", url="property-migration", module="P11",
             note="Запуск переноса → «Сверка» (XLSX)"),
        Form("Контрагенты с неполными реквизитами ГИС ГМП", "gisgmp_gaps"),
        Form("Договоры без финансовых обязательств", "no_obligations"),
    ]),
]


def form_query(form: Form) -> str:
    from urllib.parse import urlencode

    return urlencode(dict(form.preset))


def build(subsystem, code: str, params: dict) -> Table:
    report = REPORTS.get(code)
    if report is None:
        raise ReportError("Неизвестная форма")
    return report.build(subsystem, params)

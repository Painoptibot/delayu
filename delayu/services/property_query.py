"""Конструктор выборок P09: сущность, поля, отборы, группировка с итогами — по белому списку полей."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Q, Sum
from django.utils.dateparse import parse_date

from delayu.models import (
    Claim,
    HolderRequest,
    LeaseContract,
    Payment,
    PropertyAccrual,
    PropertyObject,
    PropertySubject,
)
from delayu.services.property_registry import SUBSECTIONS
from delayu.services.property_reports import Col, ReportError, Table

MAX_ROWS = 100_000
MAX_FILTERS = 5


@dataclass(frozen=True)
class F:
    path: str
    label: str
    kind: str = "text"  # text | choice | int | number | money | date | bool
    choices: tuple = ()


@dataclass(frozen=True)
class Entity:
    code: str
    label: str
    module: str
    model: type
    scope: str  # путь к подсистеме
    fields: tuple[F, ...]
    default_fields: tuple[str, ...]

    def field(self, path: str) -> F | None:
        return next((f for f in self.fields if f.path == path), None)


def _c(model, name):
    return tuple(model._meta.get_field(name).choices)


O, S, C, A, P, CL, H = PropertyObject, PropertySubject, LeaseContract, PropertyAccrual, Payment, Claim, HolderRequest

ENTITIES = {e.code: e for e in (
    Entity("objects", "Объекты реестра", "P01", O, "subsystem", (
        F("reg_number", "Реестровый номер"),
        F("subsection", "Подраздел", "choice", tuple((k, f"{k}. {v}") for k, v in SUBSECTIONS.items())),
        F("kind", "Вид объекта", "choice", _c(O, "kind")), F("name", "Наименование"), F("address", "Адрес"),
        F("cadastral_number", "Кадастровый номер"), F("oktmo", "ОКТМО"), F("purpose", "Назначение"),
        F("area", "Площадь, кв. м", "number"), F("in_treasury", "В казне", "bool"), F("status", "Статус", "choice", _c(O, "status")),
        F("included_at", "Дата включения", "date"), F("excluded_at", "Дата исключения", "date"),
        F("holder__name", "Балансодержатель"),
    ), ("reg_number", "kind", "name", "address", "area")),
    Entity("subjects", "Субъекты", "P02", S, "subsystem", (
        F("name", "Наименование / ФИО"), F("kind", "Вид", "choice", _c(S, "kind")),
        F("legal_form", "ОПФ", "choice", _c(S, "legal_form")), F("inn", "ИНН"), F("kpp", "КПП"), F("ogrn", "ОГРН"),
        F("legal_address", "Адрес"), F("is_balance_holder", "Балансодержатель", "bool"), F("is_active", "Действует", "bool"),
    ), ("name", "kind", "inn", "legal_address")),
    Entity("contracts", "Договоры", "P03", C, "subsystem", (
        F("number", "Номер договора"), F("signed_at", "Дата заключения", "date"), F("kind", "Вид договора", "choice", _c(C, "kind")),
        F("status", "Статус", "choice", _c(C, "status")), F("basis", "Основание заключения", "choice", _c(C, "basis")),
        F("tenant__name", "Арендатор"), F("tenant__inn", "ИНН арендатора"), F("date_from", "Срок с", "date"),
        F("date_to", "Срок по", "date"), F("terminated_at", "Дата прекращения", "date"), F("purpose", "Цель использования"),
    ), ("number", "signed_at", "kind", "status", "tenant__name")),
    Entity("accruals", "Начисления", "P04", A, "contract__subsystem", (
        F("contract__number", "Договор"), F("contract__kind", "Вид договора", "choice", _c(C, "kind")),
        F("contract__tenant__name", "Арендатор"), F("kind", "Вид начисления", "choice", _c(A, "kind")),
        F("period_from", "Период с", "date"), F("period_to", "Период по", "date"), F("due_date", "Срок оплаты", "date"),
        F("posted_on", "Дата учёта", "date"), F("amount", "Сумма, руб.", "money"), F("uin", "УИН"),
        F("gis_gmp_status", "Статус в ГИС ГМП"),
    ), ("contract__number", "kind", "period_from", "period_to", "due_date", "amount")),
    Entity("payments", "Платежи", "P05", P, "subsystem", (
        F("date", "Дата поступления", "date"), F("amount", "Сумма, руб.", "money"), F("doc_number", "Номер документа"),
        F("payer_name", "Плательщик"), F("payer_inn", "ИНН плательщика"), F("kbk", "КБК"), F("oktmo", "ОКТМО"),
        F("uin", "УИН"), F("status", "Статус", "choice", _c(P, "status")), F("contract__number", "Договор"),
        F("purpose", "Назначение платежа"),
    ), ("date", "amount", "payer_name", "status", "contract__number")),
    Entity("claims", "Претензии", "P06", CL, "subsystem", (
        F("number", "Номер"), F("date", "Дата", "date"), F("contract__number", "Договор"), F("tenant__name", "Должник"),
        F("debt", "Основной долг, руб.", "money"), F("penalty", "Пени, руб.", "money"), F("due_date", "Исполнить до", "date"),
        F("status", "Статус", "choice", _c(CL, "status")), F("delivery", "Способ направления", "choice", _c(CL, "delivery")),
        F("paid_after", "Оплачено после претензии, руб.", "money"),
    ), ("number", "date", "tenant__name", "debt", "penalty", "status")),
    Entity("holder_requests", "Заявки балансодержателей", "P08", H, "subsystem", (
        F("number", "Номер"), F("kind", "Вид заявки", "choice", _c(H, "kind")), F("status", "Статус", "choice", _c(H, "status")),
        F("holder__name", "Балансодержатель"), F("object__reg_number", "Объект"), F("effective_date", "Дата изменения", "date"),
        F("reviewed_at__date", "Рассмотрена", "date"),
    ), ("number", "kind", "status", "holder__name", "object__reg_number")),
)}

OPS = {
    "text": (("contains", "содержит"), ("eq", "равно"), ("startswith", "начинается с"), ("empty", "не заполнено"),
             ("filled", "заполнено")),
    "choice": (("eq", "равно"), ("ne", "не равно")),
    "int": (("eq", "="), ("gte", "≥"), ("lte", "≤"), ("gt", ">"), ("lt", "<")),
    "number": (("eq", "="), ("gte", "≥"), ("lte", "≤"), ("gt", ">"), ("lt", "<")),
    "money": (("eq", "="), ("gte", "≥"), ("lte", "≤"), ("gt", ">"), ("lt", "<")),
    "date": (("eq", "="), ("gte", "с (включительно)"), ("lte", "по (включительно)"), ("empty", "не заполнено"),
             ("filled", "заполнено")),
    "bool": (("true", "да"), ("false", "нет")),
}
NUMERIC = {"int", "number", "money"}


def _value(field: F, text: str):
    text = (text or "").strip()
    if field.kind in NUMERIC:
        try:
            return Decimal(text.replace(" ", "").replace(",", "."))
        except InvalidOperation as exc:
            raise ReportError(f"«{field.label}»: ожидается число") from exc
    if field.kind == "date":
        day = parse_date(text)
        if day is None:
            raise ReportError(f"«{field.label}»: ожидается дата")
        return day
    if field.kind == "choice" and text not in {c for c, _ in field.choices}:
        raise ReportError(f"«{field.label}»: недопустимое значение")
    if not text:
        raise ReportError(f"«{field.label}»: укажите значение отбора")
    return text


def _condition(field: F, op: str, text: str) -> Q:
    if op not in {o for o, _ in OPS[field.kind]}:
        raise ReportError(f"«{field.label}»: недопустимое условие")
    p = field.path
    if op == "empty":
        return Q(**{f"{p}__isnull": True}) | (Q(**{p: ""}) if field.kind == "text" else Q(pk__in=[]))
    if op == "filled":
        q = Q(**{f"{p}__isnull": False})
        return q & ~Q(**{p: ""}) if field.kind == "text" else q
    if op in ("true", "false"):
        return Q(**{p: op == "true"})
    value = _value(field, text)
    if op == "contains":
        return Q(**{f"{p}__icontains": value})
    if op == "startswith":
        return Q(**{f"{p}__istartswith": value})
    if op == "ne":
        return ~Q(**{p: value})
    if op == "eq" and field.kind == "text":
        return Q(**{f"{p}__iexact": value})
    return Q(**{p if op == "eq" else f"{p}__{op}": value})


def clean_spec(entity_code: str, spec: dict) -> tuple[Entity, dict]:
    """Нормализует параметры выборки по белому списку полей; ошибки — ReportError."""
    entity = ENTITIES.get(entity_code)
    if entity is None:
        raise ReportError("Выберите сущность")
    fields = [f for f in spec.get("fields") or [] if entity.field(f)] or list(entity.default_fields)
    filters = []
    for flt in (spec.get("filters") or [])[:MAX_FILTERS]:
        field = entity.field(flt.get("field") or "")
        if field is None:
            continue
        filters.append({"field": field.path, "op": flt.get("op") or OPS[field.kind][0][0], "value": str(flt.get("value") or "")})
    group = spec.get("group") or ""
    if group and not entity.field(group):
        raise ReportError("Недопустимое поле группировки")
    sums = [f for f in spec.get("sums") or [] if (fd := entity.field(f)) and fd.kind in NUMERIC]
    order = spec.get("order") or ""
    if order.lstrip("-") and not entity.field(order.lstrip("-")):
        order = ""
    try:
        limit = max(1, min(int(spec.get("limit") or 1000), MAX_ROWS))
    except (TypeError, ValueError):
        limit = 1000
    return entity, {"fields": fields, "filters": filters, "group": group, "sums": sums, "order": order, "limit": limit}


def _label(field: F, value):
    if field.kind == "choice":
        return dict(field.choices).get(value, value or "")
    if field.kind == "bool":
        return "да" if value else "нет"
    return value if value is not None else ""


def run(subsystem, entity_code: str, spec: dict, title: str = "") -> Table:
    entity, spec = clean_spec(entity_code, spec)
    qs = entity.model.objects.filter(**{entity.scope: subsystem})
    for flt in spec["filters"]:
        qs = qs.filter(_condition(entity.field(flt["field"]), flt["op"], flt["value"]))
    title = title or f"Выборка: {entity.label.lower()}"
    if spec["group"]:
        g = entity.field(spec["group"])
        sums = [entity.field(s) for s in spec["sums"]]
        rows_qs = (qs.order_by().values(g.path).annotate(n=Count("pk"), **{f"s{i}": Sum(f.path) for i, f in enumerate(sums)})
                   .order_by(g.path))
        columns = [Col(g.label, "date" if g.kind == "date" else "text"), Col("Количество", "int"),
                   *(Col(f"{f.label} — сумма", "money" if f.kind == "money" else "number") for f in sums)]
        rows = [[_label(g, r[g.path]), r["n"], *(r[f"s{i}"] or Decimal(0) for i in range(len(sums)))]
                for r in rows_qs[:spec["limit"]]]
        totals = ["Итого", sum(r[1] for r in rows), *(sum((r[2 + i] for r in rows), Decimal(0)) for i in range(len(sums)))]
        return Table(title, columns, rows, totals, f"Группировка: {g.label}")
    fields = [entity.field(f) for f in spec["fields"]]
    order = spec["order"] or "pk"
    rows_qs = qs.order_by(order, "pk").values_list(*(f.path for f in fields))[:spec["limit"]]
    columns = [Col(f.label, f.kind if f.kind in (*NUMERIC, "date") else "text") for f in fields]
    rows = [[_label(f, v) for f, v in zip(fields, row, strict=True)] for row in rows_qs]
    totals = None
    if any(f.kind == "money" for f in fields):
        totals = [sum((r[i] or Decimal(0) for r in rows), Decimal(0)) if f.kind == "money" else "" for i, f in enumerate(fields)]
        totals[0] = f"Итого строк: {len(rows)}" if fields[0].kind != "money" else totals[0]
    total = qs.count()
    notes = [f"Показаны первые {len(rows)} из {total} записей"] if total > len(rows) else []
    return Table(title, columns, rows, totals, "", notes)


def spec_from_query(data) -> dict:
    """Параметры выборки из GET-формы конструктора."""
    filters = []
    for i in range(MAX_FILTERS):
        field = (data.get(f"ff{i}") or "").strip()
        if field:
            filters.append({"field": field, "op": data.get(f"fo{i}") or "", "value": data.get(f"fv{i}") or ""})
    order = data.get("order") or ""
    if order and data.get("desc"):
        order = f"-{order}"
    return {"fields": data.getlist("fields"), "filters": filters, "group": data.get("group") or "",
            "sums": data.getlist("sums"), "order": order, "limit": data.get("limit") or 1000}


def spec_to_query(entity: str, spec: dict) -> str:
    from urllib.parse import urlencode

    pairs = [("entity", entity)] + [("fields", f) for f in spec.get("fields", [])]
    for i, flt in enumerate(spec.get("filters", [])):
        pairs += [(f"ff{i}", flt["field"]), (f"fo{i}", flt["op"]), (f"fv{i}", flt["value"])]
    order = spec.get("order") or ""
    if order:
        pairs.append(("order", order.lstrip("-")))
        if order.startswith("-"):
            pairs.append(("desc", "1"))
    if spec.get("group"):
        pairs.append(("group", spec["group"]))
    pairs += [("sums", s) for s in spec.get("sums", [])]
    pairs.append(("limit", str(spec.get("limit") or 1000)))
    return urlencode(pairs)

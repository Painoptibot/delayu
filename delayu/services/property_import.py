"""Импорт объектов реестра из XLSX: шаблон, разбор, проверка строк, загрузка выбранных строк."""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from delayu.models_property import (
    PropertyBasisDocument,
    PropertyImportBatch,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyValue,
)
from delayu.services.property_objects import include_object
from delayu.services.property_registry import (
    CADASTRAL_RE,
    KIND_ATTRS,
    REAL_ESTATE_KINDS,
    kind_attrs,
)

K = PropertyObject.Kind

BASE_COLUMNS = (
    ("kind", "Вид объекта"),
    ("name", "Наименование"),
    ("address", "Адрес"),
    ("cadastral_number", "Кадастровый номер"),
    ("oktmo", "ОКТМО"),
    ("okof", "ОКОФ"),
    ("purpose", "Назначение"),
    ("area", "Площадь, кв. м"),
    ("length_m", "Протяжённость, м"),
    ("included_at", "Дата включения в реестр"),
    ("in_treasury", "В казне"),
    ("holder_inn", "ИНН правообладателя"),
    ("holder_name", "Наименование правообладателя"),
    ("right_kind", "Вид права"),
    ("right_date", "Дата возникновения права"),
    ("basis", "Документ-основание включения"),
    ("balance", "Балансовая стоимость, руб."),
    ("legacy_id", "Ключ в ПК SAUMI"),
)


def _attr_columns() -> list[tuple[str, str]]:
    seen, cols = set(), []
    for attrs in KIND_ATTRS.values():
        for attr in attrs:
            if attr.label not in seen:
                seen.add(attr.label)
                cols.append((f"attr:{attr.code}", attr.label))
    return cols


def all_columns() -> list[tuple[str, str]]:
    return list(BASE_COLUMNS) + _attr_columns()


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower().replace("ё", "е")


KIND_LOOKUP = {**{_norm(v): v for v in K.values}, **{_norm(label): v for v, label in K.choices}}
RIGHT_LOOKUP = {
    **{_norm(v): v for v in PropertyRight.Kind.values},
    **{_norm(label): v for v, label in PropertyRight.Kind.choices},
    "оперативное управление": PropertyRight.Kind.OPERATIVE,
    "хозяйственное ведение": PropertyRight.Kind.ECONOMIC,
    "пбп": PropertyRight.Kind.PERMANENT_USE,
    "собственность": PropertyRight.Kind.OWNERSHIP,
}
YES = {"да", "1", "true", "истина", "+", "yes", "в казне"}


def template_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Объекты"
    cols = all_columns()
    ws.append([label for _, label in cols])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    example = {
        "kind": "Здание", "name": "Здание детского сада", "address": "г. Краснодар, ул. Примерная, 10",
        "cadastral_number": "23:43:0000000:1234", "area": 1250.5, "included_at": "01.02.2020",
        "in_treasury": "нет", "holder_inn": "2310000000", "holder_name": "МБДОУ «Детский сад № 1»",
        "right_kind": "Оперативное управление", "right_date": "01.02.2020",
        "basis": "Постановление № 123 от 15.01.2020", "balance": 15000000, "legacy_id": "SAUMI-0001",
        "attr:floors": 2, "attr:year_built": 1985,
    }
    ws.append([example.get(key, "") for key, _ in cols])
    ref = wb.create_sheet("Справочники")
    ref.append(["Вид объекта", "Вид права"])
    kinds = [label for _, label in K.choices]
    rights = [label for _, label in PropertyRight.Kind.choices]
    for i in range(max(len(kinds), len(rights))):
        ref.append([kinds[i] if i < len(kinds) else "", rights[i] if i < len(rights) else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cell_str(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse_date(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007
        except ValueError:
            continue
    raise ValueError(text)


def _parse_decimal(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    try:
        return Decimal(str(value).replace(" ", "").replace("\xa0", "").replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(str(value)) from exc


def read_rows(content: bytes) -> list[dict]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None)
    if not header:
        return []
    by_label = {_norm(label): key for key, label in all_columns()}
    by_label.update({_norm(key): key for key, _ in BASE_COLUMNS})
    keys = [by_label.get(_norm(h)) for h in header]
    if "kind" not in keys or "name" not in keys:
        raise ValueError("В первой строке нет обязательных колонок «Вид объекта» и «Наименование».")
    result = []
    for index, values in enumerate(rows, start=2):
        if not values or all(v in (None, "") for v in values):
            continue
        raw = {key: values[i] for i, key in enumerate(keys) if key and i < len(values)}
        result.append({"row": index, "raw": raw})
    return result


def validate_row(subsystem, raw: dict, seen: dict) -> dict:
    errors, warnings, data = [], [], {}
    kind = KIND_LOOKUP.get(_norm(raw.get("kind")))
    if not kind:
        errors.append(f"Неизвестный вид объекта «{_cell_str(raw.get('kind'))}»")
    data["kind"] = kind
    for key in ("name", "address", "oktmo", "okof", "purpose", "legacy_id", "holder_inn", "holder_name", "basis"):
        data[key] = _cell_str(raw.get(key))
    if not data["name"]:
        errors.append("Не указано наименование")
    cad = _cell_str(raw.get("cadastral_number"))
    data["cadastral_number"] = cad
    if cad and not CADASTRAL_RE.match(cad):
        errors.append(f"Неверный формат кадастрового номера «{cad}»")
    if kind in REAL_ESTATE_KINDS and not cad:
        warnings.append("Нет кадастрового номера")
    for key in ("area", "length_m", "balance"):
        try:
            value = _parse_decimal(raw.get(key))
            data[key] = format(value, "f") if value is not None else None
        except ValueError:
            errors.append(f"Не число: «{raw.get(key)}»")
            data[key] = None
    for key in ("included_at", "right_date"):
        try:
            value = _parse_date(raw.get(key))
            data[key] = value.isoformat() if value else None
        except ValueError:
            errors.append(f"Неверная дата «{raw.get(key)}»")
            data[key] = None
    if not data["included_at"]:
        errors.append("Не указана дата включения в реестр")
    data["in_treasury"] = _norm(raw.get("in_treasury")) in YES
    right_text = _norm(raw.get("right_kind"))
    data["right_kind"] = RIGHT_LOOKUP.get(right_text) if right_text else None
    if right_text and not data["right_kind"]:
        errors.append(f"Неизвестный вид права «{raw.get('right_kind')}»")

    attrs = {}
    for attr in kind_attrs(kind) if kind else ():
        value = raw.get(f"attr:{attr.code}")
        if value in (None, ""):
            continue
        try:
            if attr.type == "int":
                attrs[attr.code] = int(_parse_decimal(value))
            elif attr.type == "decimal":
                attrs[attr.code] = format(_parse_decimal(value), "f")
            elif attr.type == "bool":
                attrs[attr.code] = _norm(value) in YES
            elif attr.type == "choice":
                lookup = {_norm(v): v for v, _ in attr.choices} | {_norm(lbl): v for v, lbl in attr.choices}
                if _norm(value) not in lookup:
                    raise ValueError
                attrs[attr.code] = lookup[_norm(value)]
            else:
                attrs[attr.code] = _cell_str(value)
        except (ValueError, TypeError):
            errors.append(f"{attr.label}: недопустимое значение «{value}»")
    data["attrs"] = attrs

    if cad:
        if cad in seen["cad"]:
            errors.append(f"Кадастровый номер повторяется в файле (строка {seen['cad'][cad]})")
        elif PropertyObject.objects.filter(subsystem=subsystem, cadastral_number=cad, status=PropertyObject.Status.ACTIVE).exists():
            errors.append("Объект с таким кадастровым номером уже в реестре")
    if data["legacy_id"]:
        if data["legacy_id"] in seen["legacy"]:
            errors.append(f"Ключ SAUMI повторяется в файле (строка {seen['legacy'][data['legacy_id']]})")
        elif PropertyObject.objects.filter(subsystem=subsystem, legacy_id=data["legacy_id"]).exists():
            errors.append("Объект с таким ключом SAUMI уже загружен")

    inn = data["holder_inn"]
    data["holder_id"] = None
    if inn:
        if not inn.isdigit() or len(inn) not in (10, 12):
            errors.append(f"Неверный ИНН правообладателя «{inn}»")
        else:
            subject = PropertySubject.objects.filter(subsystem=subsystem, inn=inn).first()
            if subject:
                data["holder_id"] = subject.pk
            elif data["holder_name"]:
                warnings.append("Правообладатель будет добавлен в субъекты")
            else:
                errors.append("Правообладатель с таким ИНН не найден, укажите наименование")
    if data["right_kind"] and not inn:
        errors.append("Для вида права укажите ИНН правообладателя")
    return {"errors": errors, "warnings": warnings, "data": data}


def build_preview(subsystem, content: bytes, file_name: str, user) -> PropertyImportBatch:
    parsed = read_rows(content)
    seen = {"cad": {}, "legacy": {}}
    rows = []
    for item in parsed:
        checked = validate_row(subsystem, item["raw"], seen)
        data = checked["data"]
        if data["cadastral_number"]:
            seen["cad"].setdefault(data["cadastral_number"], item["row"])
        if data["legacy_id"]:
            seen["legacy"].setdefault(data["legacy_id"], item["row"])
        rows.append({"row": item["row"], **checked, "object_id": None})
    return PropertyImportBatch.objects.create(
        subsystem=subsystem,
        file_name=file_name[:255],
        rows=rows,
        total=len(rows),
        valid=sum(1 for r in rows if not r["errors"]),
        created_by=user,
    )


@transaction.atomic
def apply_batch(batch: PropertyImportBatch, selected_rows: set[int], user) -> int:
    batch = PropertyImportBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.status != PropertyImportBatch.Status.PREVIEW:
        raise ValueError("Пакет уже обработан")
    subsystem = batch.subsystem
    applied = 0
    for row in batch.rows:
        if row["errors"] or row["row"] not in selected_rows:
            continue
        data = row["data"]
        holder = None
        if data["holder_inn"]:
            holder = PropertySubject.objects.filter(subsystem=subsystem, inn=data["holder_inn"]).first()
            if holder is None:
                holder = PropertySubject.objects.create(
                    subsystem=subsystem, inn=data["holder_inn"], name=data["holder_name"],
                    kind=PropertySubject.Kind.LEGAL if len(data["holder_inn"]) == 10 else PropertySubject.Kind.PERSON,
                    is_balance_holder=data["right_kind"] in (PropertyRight.Kind.OPERATIVE, PropertyRight.Kind.ECONOMIC),
                )
        basis = None
        if data["basis"]:
            basis = PropertyBasisDocument.objects.create(
                subsystem=subsystem, kind=PropertyBasisDocument.Kind.OTHER, title=data["basis"][:512]
            )
        included = date.fromisoformat(data["included_at"])
        fields = {
            key: data[key]
            for key in ("name", "address", "cadastral_number", "oktmo", "okof", "purpose")
        }
        fields["area"] = Decimal(data["area"]) if data["area"] else None
        fields["length_m"] = Decimal(data["length_m"]) if data["length_m"] else None
        fields["in_treasury"] = data["in_treasury"]
        fields["holder"] = holder
        if data["kind"] not in REAL_ESTATE_KINDS:
            for key in ("cadastral_number", "area", "length_m", "oktmo"):
                fields.pop(key)
        obj = include_object(
            subsystem, kind=data["kind"], fields=fields, attrs=data["attrs"], included_at=included,
            basis=basis, author=user, legacy_id=data["legacy_id"],
        )
        if data["right_kind"] and holder:
            PropertyRight.objects.create(
                object=obj, kind=data["right_kind"], holder=holder,
                date_from=date.fromisoformat(data["right_date"]) if data["right_date"] else included, basis=basis,
            )
        if data["balance"]:
            PropertyValue.objects.create(
                object=obj, kind=PropertyValue.Kind.BALANCE, amount=Decimal(data["balance"]), date=included
            )
        row["object_id"] = obj.pk
        applied += 1
    batch.applied = applied
    batch.status = PropertyImportBatch.Status.APPLIED
    batch.applied_at = timezone.now()
    batch.save(update_fields=["rows", "applied", "status", "applied_at"])
    return applied

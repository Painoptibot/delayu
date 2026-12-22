"""Открытые сведения: перечень имущества для поддержки МСП и реестр муниципального имущества без персональных данных.

Публикуются только объекты, числящиеся в реестре; правообладатель-физлицо не раскрывается (152-ФЗ).
Ссылка на объект в НСПД строится по кадастровому номеру.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from urllib.parse import quote

from django.db.models import Q

from delayu.models_property import PropertyLegalState, PropertyObject, PropertySubject

NSPD_URL = "https://nspd.gov.ru/map?thematic=PKK&query={}"
COLUMNS = [
    ("reg_number", "Реестровый номер"), ("kind", "Вид объекта"), ("name", "Наименование"), ("address", "Адрес"),
    ("cadastral_number", "Кадастровый номер"), ("area", "Площадь, кв. м"), ("purpose", "Назначение"),
    ("holder", "Правообладатель"), ("treasury", "Казна"),
]
SMP_COLUMNS = [*COLUMNS[:7], ("included", "Включён в перечень"), ("basis", "Основание включения")]


def _holder(obj: PropertyObject) -> str:
    if obj.holder_id is None or obj.holder.kind == PropertySubject.Kind.PERSON:
        return ""
    return obj.holder.name


def _row(obj: PropertyObject) -> dict:
    return {
        "reg_number": obj.reg_number, "kind": obj.get_kind_display(), "name": obj.name, "address": obj.address,
        "cadastral_number": obj.cadastral_number, "area": str(obj.area) if obj.area is not None else "",
        "purpose": obj.purpose, "holder": _holder(obj), "treasury": "да" if obj.in_treasury else "нет",
        "nspd": NSPD_URL.format(quote(obj.cadastral_number)) if obj.cadastral_number else "",
    }


def registry(subsystem, day: date, *, q: str = "", kind: str = "") -> list[dict]:
    qs = (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE, included_at__lte=day)
          .select_related("holder").order_by("reg_number"))
    if kind in PropertyObject.Kind.values:
        qs = qs.filter(kind=kind)
    if q:
        qs = qs.filter(Q(reg_number__icontains=q) | Q(name__icontains=q) | Q(address__icontains=q)
                       | Q(cadastral_number__icontains=q))
    return [_row(o) for o in qs]


def smp_list(subsystem, day: date) -> list[dict]:
    states = (PropertyLegalState.objects
              .filter(object__subsystem=subsystem, object__status=PropertyObject.Status.ACTIVE,
                      kind=PropertyLegalState.Kind.SMP_LIST, date_from__lte=day)
              .filter(Q(date_to__isnull=True) | Q(date_to__gt=day))
              .select_related("object", "object__holder", "basis").order_by("object__reg_number"))
    rows = []
    for state in states:
        row = _row(state.object)
        basis = state.basis
        basis_text = ""
        if basis is not None:
            basis_text = f"{basis.get_kind_display()} № {basis.number}" + (f" от {basis.date:%d.%m.%Y}" if basis.date else "")
        row.update(included=f"{state.date_from:%d.%m.%Y}", basis=basis_text)
        rows.append(row)
    return rows


PUBLIC_LAYERS = (
    ("smp", "Перечень для МСП", "#0277bd"),
    ("registry", "Остальной реестр", "#1f3a68"),
)


def _smp_ids(subsystem, day: date) -> set[int]:
    return set(
        PropertyLegalState.objects.filter(
            object__subsystem=subsystem, object__status=PropertyObject.Status.ACTIVE,
            kind=PropertyLegalState.Kind.SMP_LIST, date_from__lte=day,
        ).filter(Q(date_to__isnull=True) | Q(date_to__gt=day)).values_list("object_id", flat=True)
    )


def map_collection(subsystem, day: date, *, reg_number: str = "") -> tuple[dict, dict]:
    """Публичная карта: те же объекты, что в открытом реестре, и только уже публикуемые поля.

    Объект перечня МСП попадает в слой «smp», остальные — в «registry». Без точки и без контура на карту не выводятся.
    """
    from delayu.services.property_geo import is_line

    smp_ids = _smp_ids(subsystem, day)
    counts = {"smp": 0, "registry": 0, "unplaced": 0}
    features = []
    objects = (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE, included_at__lte=day)
               .select_related("holder", "point", "contour").order_by("reg_number"))
    if reg_number:
        objects = objects.filter(reg_number=reg_number)
    for obj in objects:
        layer = "smp" if obj.pk in smp_ids else "registry"
        contour = getattr(obj, "contour", None)
        point = getattr(obj, "point", None)
        if contour is None and point is None:
            counts["unplaced"] += 1
            continue
        counts[layer] += 1
        geometry = contour.geometry if contour is not None else {
            "type": "Point", "coordinates": [float(point.lng), float(point.lat)],
        }
        row = _row(obj)
        features.append({
            "type": "Feature", "geometry": geometry,
            "properties": {
                "layer": layer, "reg_number": row["reg_number"], "title": f"{obj.reg_number} — {obj.name}",
                "address": row["address"], "cadastral": row["cadastral_number"], "kind": row["kind"],
                "area": row["area"], "purpose": row["purpose"], "holder": row["holder"],
                "treasury": row["treasury"], "nspd": row["nspd"],
                "line": bool(contour is not None and is_line(contour.geometry)),
            },
        })
    return {"type": "FeatureCollection", "features": features}, counts


def to_csv(rows: list[dict], columns) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([label for _, label in columns])
    for r in rows:
        writer.writerow([r.get(key, "") for key, _ in columns])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def to_json(rows: list[dict], columns, *, title: str, day: date, publisher: str) -> bytes:
    data = {
        "title": title, "publisher": publisher, "valid": f"{day:%Y-%m-%d}", "format": "Открытые данные, UTF-8",
        "structure": [{"name": key, "title": label} for key, label in columns],
        "data": [{key: r.get(key, "") for key, _ in columns} for r in rows],
    }
    return json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")

"""Аналитика контура: сверка реестра с ЕГРН и доходность имущества (пустующие, недополученный доход, низкие ставки)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median

from django.db.models import Q
from django.utils import timezone

from delayu.models_property import PropertyObject

ZERO = Decimal(0)
EXTRACT_FRESH_DAYS = 365
# Ставка ниже медианы своего вида на треть и больше — повод проверить методику и условия договора.
BELOW_SHARE = Decimal("0.7")
KIND_GROUPS = {"land": "Земельные участки", "building": "Здания", "structure": "Сооружения", "premise": "Помещения",
               "parking": "Машино-места", "unfinished": "ОНС", "enk": "ЕНК"}


# --- сверка с ЕГРН -----------------------------------------------------------------------------

def egrn_state(subsystem, today: date | None = None) -> list[dict]:
    """По каждому объекту с кадастровым номером: последняя выписка и расхождения карточки с ней."""
    from delayu.models_property_integrations import PropertyExchange as X

    today = today or timezone.localdate()
    objects = (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
               .exclude(cadastral_number="").order_by("reg_number"))
    last = {}
    for ex in (X.objects.filter(subsystem=subsystem, service=X.Service.EGRN, object__in=objects)
               .order_by("object_id", "-created_at")):
        last.setdefault(ex.object_id, ex)
    rows = []
    for obj in objects:
        ex = last.get(obj.pk)
        diff = list(ex.diff or []) if ex and ex.status == X.Status.ANSWERED else []
        if ex is None:
            state, level = "Выписка не запрашивалась", "warning"
        elif ex.status == X.Status.SENT:
            state, level = "Ждёт ответа Росреестра", "secondary"
        elif ex.status in (X.Status.REJECTED, X.Status.ERROR):
            state, level = f"{ex.get_status_display()}: {ex.error[:80]}" if ex.error else ex.get_status_display(), "danger"
        elif diff:
            state, level = f"Расхождений: {len(diff)}", "danger"
        elif ex.answered_at and (today - timezone.localtime(ex.answered_at).date()).days > EXTRACT_FRESH_DAYS:
            state, level = "Выписка старше года", "warning"
        else:
            state, level = "Совпадает", "success"
        by_code = {}
        for d in diff:
            code = d.get("code", "")
            key = "rights" if code.startswith(("right", "holder", "encumbrance")) else code
            card = str(d.get("card") or "—")
            card = "нет" if card == "—" or card.lower().startswith("нет в карточке") else card
            by_code.setdefault(key, []).append(f"{d.get('label')}: в карточке {card}, в ЕГРН {d.get('egrn')}")
        rows.append({
            "object": obj, "exchange": ex, "state": state, "level": level, "diff": diff,
            "answered": timezone.localtime(ex.answered_at).date() if ex and ex.answered_at else None,
            "area": "; ".join(by_code.pop("area", [])), "rights": "; ".join(by_code.pop("rights", [])),
            "cadastral_value": "; ".join(by_code.pop("cadastral_value", [])),
            "other": "; ".join(v for items in by_code.values() for v in items),
        })
    return rows


def egrn_summary(rows: list[dict]) -> dict:
    return {
        "total": len(rows),
        "match": sum(1 for r in rows if r["level"] == "success"),
        "diff": sum(1 for r in rows if r["diff"]),
        "missing": sum(1 for r in rows if r["exchange"] is None),
        "stale": sum(1 for r in rows if r["state"] == "Выписка старше года"),
    }


# --- доходность --------------------------------------------------------------------------------

@dataclass
class YieldRow:
    kind: str
    object: PropertyObject
    contract: object
    area: Decimal
    rate: Decimal | None
    median: Decimal | None
    lost: Decimal


def _group(obj: PropertyObject) -> str:
    return obj.kind if obj.kind in KIND_GROUPS else ""


def _area(obj: PropertyObject) -> Decimal:
    return obj.area if obj.area and obj.area > 0 else ZERO


def yield_analysis(subsystem, day: date | None = None) -> dict:
    """Пустующие объекты казны и договоры со ставкой ниже медианы по своему виду объекта.

    Медиана — годовая плата за кв. м по действующим договорам того же вида объекта в контуре.
    Это ориентир для проверки, а не рыночная оценка: оценка по 135-ФЗ вносится отчётом оценщика.
    """
    from delayu.models_property_contracts import LeaseContract
    from delayu.services.property_reports import _annual

    day = day or timezone.localdate()
    live = (LeaseContract.objects.filter(subsystem=subsystem, status=LeaseContract.Status.ACTIVE)
            .filter(Q(date_to__isnull=True) | Q(date_to__gte=day)).select_related("tenant")
            .prefetch_related("obligations", "items__object"))
    paid_kinds = {LeaseContract.Kind.LEASE_TREASURY, LeaseContract.Kind.LEASE_HOLDER, LeaseContract.Kind.LEASE_LAND_MO,
                  LeaseContract.Kind.LEASE_LAND_UNDIV}
    leased_ids, samples, contracts = set(), {}, []
    for c in live:
        items = list(c.items.all())
        leased_ids.update(i.object_id for i in items)
        if len(items) != 1 or c.kind not in paid_kinds:
            continue
        obj = items[0].object
        annual, area = _annual(c, day), items[0].area or _area(obj)
        if not annual or not area or not _group(obj):
            continue
        rate = (annual / area).quantize(Decimal("0.01"))
        samples.setdefault(_group(obj), []).append(rate)
        contracts.append((c, obj, area, rate))
    medians = {k: Decimal(str(median(v))).quantize(Decimal("0.01")) for k, v in samples.items() if v}
    vacant, below = [], []
    candidates = (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
                                                in_treasury=True, subsection__startswith="1.")
                  .exclude(pk__in=leased_ids).order_by("reg_number"))
    for obj in candidates:
        m, area = medians.get(_group(obj)), _area(obj)
        vacant.append(YieldRow("vacant", obj, None, area, None, m, (m * area).quantize(Decimal("0.01")) if m and area else ZERO))
    for c, obj, area, rate in contracts:
        m = medians.get(_group(obj))
        if m and len(samples.get(_group(obj), [])) >= 2 and rate < m * BELOW_SHARE:
            below.append(YieldRow("below", obj, c, area, rate, m, ((m - rate) * area).quantize(Decimal("0.01"))))
    vacant.sort(key=lambda r: r.lost, reverse=True)
    below.sort(key=lambda r: r.lost, reverse=True)
    return {
        "vacant": vacant, "below": below, "medians": {KIND_GROUPS[k]: v for k, v in medians.items()},
        "samples": {KIND_GROUPS[k]: len(v) for k, v in samples.items()},
        "vacant_lost": sum((r.lost for r in vacant), ZERO), "below_lost": sum((r.lost for r in below), ZERO),
        "on_date": day,
    }

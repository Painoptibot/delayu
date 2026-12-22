"""Очередь по реестру: ЕГРН, кадастр, преобразования объектов, конфликты решений."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyDisposal, PropertyObject, PropertyRight
from delayu.models_property_casework import PropertyDecision
from delayu.models_property_integrations import PropertyExchange
from delayu.models_property_ops import PropertyObjectTransform, PropertyOpsQueue
from delayu.services import property_casework as cw
from delayu.services import property_history as hist
from delayu.services import property_ops as ops
from delayu.services.property_decisions import (
    ASSIGN_RIGHT,
    DISPOSAL,
    ENCUMBRANCE,
    LAND_ONLY,
    NEEDS_OBJECT,
    NEEDS_RECIPIENT,
)
from delayu.services.property_egrn import valid_cadastral
from delayu.services.property_objects import (
    change_object,
    exclude_object,
    include_object,
)

D = PropertyDecision
K = D.Kind

SHARE_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")


class RegistryOpsError(ops.PropertyOpsError):
    pass


def scan_egrn_diffs(subsystem) -> int:
    """Обмены ЕГРН с расхождениями и незакрытым статусом."""
    count = 0
    qs = PropertyExchange.objects.filter(
        subsystem=subsystem,
        service=PropertyExchange.Service.EGRN,
        status__in=(PropertyExchange.Status.ANSWERED, PropertyExchange.Status.SENT),
    ).exclude(diff=[]).select_related("object")
    for ex in qs:
        if not ex.diff:
            continue
        obj = ex.object
        title = f"Расхождения ЕГРН: {obj.reg_number if obj else ex.key}"
        body = "; ".join(f"{row.get('label', row.get('code'))}: карточка — {row.get('card')}, выписка — {row.get('egrn')}"
                         for row in ex.diff[:5])
        url = reverse("property-integrations") + f"?service=egrn&exchange={ex.pk}"
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.EGRN_DIFF, f"egrn:{ex.pk}",
            title=title, body=body, url=url, object=obj, exchange=ex,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"diff_codes": [r.get("code") for r in ex.diff]},
        )
        count += 1
    return count


def scan_no_cadastre(subsystem) -> int:
    """Активные объекты недвижимости без кадастрового номера или с номером не по формату."""
    count = 0
    qs = PropertyObject.objects.filter(
        subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
        kind__in=(PropertyObject.Kind.LAND, PropertyObject.Kind.BUILDING, PropertyObject.Kind.STRUCTURE,
                  PropertyObject.Kind.PREMISE, PropertyObject.Kind.PARKING),
    )
    for obj in qs:
        cad = (obj.cadastral_number or "").strip()
        if cad and valid_cadastral(cad):
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.NO_CADASTRE, f"nocad:{obj.pk}",
            title=f"Нет кадастрового номера: {obj.reg_number}",
            body=obj.address or obj.name,
            url=reverse("property-object-detail", args=[obj.pk]),
            object=obj,
            priority=PropertyOpsQueue.Priority.NORMAL,
        )
        count += 1
    return count


def precheck_decision(decision: D) -> list[dict]:
    """Проверка перед исполнением: конфликты по объектам; создаёт задачи decision_conflict."""
    conflicts: list[dict] = []
    if decision.status not in (D.Status.SIGNED, D.Status.APPROVAL, D.Status.DRAFT):
        conflicts.append({"code": "status", "message": "Решение не готово к исполнению", "object": None})
    if decision.kind in NEEDS_RECIPIENT and not decision.recipient_id:
        conflicts.append({"code": "recipient", "message": "Не указан получатель", "object": None})
    for item in decision.items.select_related("object"):
        obj = item.object
        label = obj.reg_number if obj else (item.cadastral_number or item.description or "без объекта")
        if decision.kind in NEEDS_OBJECT and obj is None and not (item.description or item.cadastral_number):
            conflicts.append({"code": "object", "message": "Нет объекта в пункте решения", "object": None})
            continue
        if obj is None:
            continue
        if obj.subsystem_id != decision.subsystem_id:
            conflicts.append({"code": "subsystem", "message": f"{label}: объект другого контура", "object": obj})
        if obj.status == PropertyObject.Status.EXCLUDED:
            conflicts.append({"code": "excluded", "message": f"{label}: объект исключён из реестра", "object": obj})
        if decision.kind in LAND_ONLY and obj.kind != PropertyObject.Kind.LAND:
            conflicts.append({"code": "land", "message": f"{label}: нужен земельный участок", "object": obj})
        if decision.kind in ASSIGN_RIGHT and obj.in_treasury:
            conflicts.append({"code": "treasury", "message": f"{label}: объект в казне — проверьте права", "object": obj})
        if decision.kind in DISPOSAL and obj.status != PropertyObject.Status.ACTIVE:
            conflicts.append({"code": "status_obj", "message": f"{label}: объект не в реестре", "object": obj})
        if decision.kind in ENCUMBRANCE and decision.recipient_id and obj.holder_id == decision.recipient_id:
            conflicts.append({"code": "beneficiary", "message": f"{label}: получатель совпадает с правообладателем", "object": obj})
    for row in conflicts:
        obj = row.get("object")
        if obj is None:
            fp = f"decision:{decision.pk}:{row['code']}"
        else:
            fp = f"decision:{decision.pk}:obj:{obj.pk}:{row['code']}"
        ops.upsert_item(
            decision.subsystem, PropertyOpsQueue.Kind.DECISION_CONFLICT, fp,
            title=f"Конфликт исполнения решения {decision.number}",
            body=row["message"],
            url=reverse("property-decision-detail", args=[decision.pk]),
            object=obj,
            payload={"decision_id": decision.pk, "code": row["code"]},
            priority=PropertyOpsQueue.Priority.URGENT,
        )
    return conflicts


@transaction.atomic
def create_transform(subsystem, *, kind: str, day: date, source_ids: list[int], parts: list[dict],
                       number: str = "", note: str = "", user=None) -> PropertyObjectTransform:
    if kind not in PropertyObjectTransform.Kind.values:
        raise RegistryOpsError("Неизвестный вид преобразования")
    if not source_ids:
        raise RegistryOpsError("Укажите исходные объекты")
    if not number:
        number = cw.next_number(subsystem, "transform", "ПР", day.year)
    sources = list(PropertyObject.objects.filter(subsystem=subsystem, pk__in=source_ids))
    if len(sources) != len(set(source_ids)):
        raise RegistryOpsError("Не все исходные объекты найдены в реестре")
    return PropertyObjectTransform.objects.create(
        subsystem=subsystem, number=number, kind=kind, day=day, note=note,
        source_ids=source_ids, parts=parts, author=user,
    )


@transaction.atomic
def apply_transform(transform: PropertyObjectTransform, *, user=None) -> PropertyObjectTransform:
    if transform.status != PropertyObjectTransform.Status.DRAFT:
        raise RegistryOpsError("Преобразование уже исполнено или отменено")
    sources = list(PropertyObject.objects.filter(subsystem=transform.subsystem, pk__in=transform.source_ids))
    if len(sources) != len(transform.source_ids):
        raise RegistryOpsError("Исходные объекты изменились — обновите проект")
    day = transform.day
    result_ids: list[int] = []
    try:
        if transform.kind == PropertyObjectTransform.Kind.MERGE:
            if len(sources) < 2:
                raise RegistryOpsError("Для слияния нужно не менее двух объектов")
            part = transform.parts[0] if transform.parts else {}
            fields = {
                "name": part.get("name") or sources[0].name,
                "address": part.get("address") or sources[0].address,
                "cadastral_number": part.get("cadastral_number") or sources[0].cadastral_number,
                "purpose": part.get("purpose") or sources[0].purpose,
            }
            attrs = {}
            if part.get("area"):
                attrs["area"] = part["area"]
            merged = include_object(
                transform.subsystem, kind=sources[0].kind, fields=fields, attrs=attrs,
                included_at=day, author=user,
            )
            result_ids.append(merged.pk)
            for src in sources:
                exclude_object(src, kind=PropertyDisposal.Kind.OTHER, day=day, author=user,
                               note=f"Слияние в {merged.reg_number} ({transform.number})")
        elif transform.kind == PropertyObjectTransform.Kind.SPLIT:
            for src in sources:
                for part in transform.parts:
                    fields = {
                        "name": part.get("name") or src.name,
                        "address": part.get("address") or src.address,
                        "cadastral_number": part.get("cadastral_number", ""),
                        "purpose": part.get("purpose") or src.purpose,
                        "parent": src,
                    }
                    attrs = {"area": part.get("area")} if part.get("area") else {}
                    child = include_object(
                        transform.subsystem, kind=src.kind, fields=fields, attrs=attrs,
                        included_at=day, author=user,
                    )
                    result_ids.append(child.pk)
                exclude_object(src, kind=PropertyDisposal.Kind.OTHER, day=day, author=user,
                               note=f"Раздел на части ({transform.number})")
        elif transform.kind == PropertyObjectTransform.Kind.EXTRACT:
            for src in sources:
                part = next((p for p in transform.parts if p.get("source_id") == src.pk), transform.parts[0] if transform.parts else {})
                area_new = part.get("source_area")
                if area_new:
                    change_object(src, fields={}, attrs={"area": area_new}, effective=day, author=user,
                                    note=f"Выделение части ({transform.number})")
                fields = {
                    "name": part.get("name") or f"Часть {src.reg_number}",
                    "address": part.get("address") or src.address,
                    "cadastral_number": part.get("cadastral_number", ""),
                    "purpose": part.get("purpose") or src.purpose,
                    "parent": src,
                }
                attrs = {"area": part.get("area")} if part.get("area") else {}
                extracted = include_object(
                    transform.subsystem, kind=src.kind, fields=fields, attrs=attrs,
                    included_at=day, author=user,
                )
                result_ids.append(extracted.pk)
    except hist.HistoryError as exc:
        raise RegistryOpsError(str(exc)) from exc
    transform.result_ids = result_ids
    transform.status = PropertyObjectTransform.Status.APPLIED
    transform.applied_at = timezone.now()
    transform.save(update_fields=["result_ids", "status", "applied_at"])
    return transform


def validate_share(right: PropertyRight) -> Decimal:
    """Проверяет запись доли в праве; возвращает долю в виде Decimal (0–1)."""
    if right.kind != PropertyRight.Kind.COMMON_SHARE:
        raise RegistryOpsError("Доля проверяется только для общей долевой собственности")
    raw = (right.share or "").strip().replace(",", ".")
    if not raw:
        raise RegistryOpsError("Укажите размер доли (например 1/2 или 25 %)")
    if raw.endswith("%"):
        try:
            value = Decimal(raw[:-1].strip()) / Decimal(100)
        except InvalidOperation as exc:
            raise RegistryOpsError("Некорректный процент доли") from exc
    else:
        m = SHARE_RE.match(raw)
        if m:
            num, den = int(m.group(1)), int(m.group(2))
            if den <= 0:
                raise RegistryOpsError("Знаменатель доли должен быть больше нуля")
            value = Decimal(num) / Decimal(den)
        else:
            try:
                value = Decimal(raw)
            except InvalidOperation as exc:
                raise RegistryOpsError("Доля должна быть дробью (1/2), процентом или десятичным числом") from exc
            if value > 1:
                value = value / Decimal(100)
    if value <= 0 or value > 1:
        raise RegistryOpsError("Доля должна быть в пределах от 0 до 100 %")
    return value.quantize(Decimal("0.000001"))
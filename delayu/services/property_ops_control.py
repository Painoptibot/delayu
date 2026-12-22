"""Очередь по контролю: предписания, свободная казна, план проверок, фото рядом с координатами."""

from __future__ import annotations

import math
from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyObject
from delayu.models_property_claims import Lawsuit
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_control import ControlEvent, ControlPhoto, ControlViolation
from delayu.models_property_ops import PropertyOpsQueue
from delayu.models_property_requests import PropertyAppeal
from delayu.services import property_ops as ops
from delayu.services.property_control import overdue_violations
from delayu.services.property_debt import contract_balance

E, V = ControlEvent, ControlViolation


def scan_control_followups(subsystem, today: date | None = None) -> int:
    today = today or timezone.localdate()
    count = 0
    for violation in overdue_violations(subsystem, today).select_related("event", "event__object"):
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.CONTROL_FOLLOWUP, f"ctrl:presc:{violation.pk}",
            title=f"Просрочено предписание {violation.prescription_number or violation.pk}",
            body=violation.description[:500],
            url=reverse("property-control-detail", args=[violation.event_id]),
            object=violation.event.object,
            due_date=violation.deadline,
            priority=PropertyOpsQueue.Priority.URGENT,
            payload={"violation_id": violation.pk, "kind": "prescription"},
        )
        count += 1
    referred = V.objects.filter(
        event__subsystem=subsystem, status=V.Status.REFERRED, referred_at__isnull=False,
    ).select_related("event", "event__subject")
    for violation in referred:
        subject = violation.event.subject
        if subject and Lawsuit.objects.filter(subsystem=subsystem, defendant=subject).exists():
            continue
        if "суд" not in (violation.referred_to or "").lower():
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.CONTROL_FOLLOWUP, f"ctrl:ref:{violation.pk}",
            title=f"Материалы направлены, нет иска: {violation.event.number}",
            body=violation.referred_to[:255],
            url=reverse("property-control-detail", args=[violation.event_id]),
            subject=subject,
            due_date=violation.referred_at + timedelta(days=60) if violation.referred_at else today,
            payload={"violation_id": violation.pk, "kind": "referral"},
        )
        count += 1
    return count


def scan_free_fund(subsystem, today: date | None = None) -> int:
    today = today or timezone.localdate()
    leased = set(
        LeaseContract.objects.filter(subsystem=subsystem, status=LeaseContract.Status.ACTIVE)
        .values_list("items__object_id", flat=True)
    )
    count = 0
    qs = PropertyObject.objects.filter(
        subsystem=subsystem, status=PropertyObject.Status.ACTIVE, in_treasury=True,
    ).exclude(pk__in=leased)
    for obj in qs:
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.FREE_FUND, f"free:{obj.pk}",
            title=f"Свободный объект казны: {obj.reg_number}",
            body=obj.address or obj.name,
            url=reverse("property-object-detail", args=[obj.pk]),
            object=obj,
            priority=PropertyOpsQueue.Priority.LOW,
        )
        count += 1
    return count


def plan_risks(subsystem) -> list[dict]:
    """Оценка объектов для плана обследований: долг, истёкший договор, жалобы, самовольное использование."""
    today = timezone.localdate()
    scores: dict[int, dict] = {}
    contracts = LeaseContract.objects.filter(subsystem=subsystem, status=LeaseContract.Status.ACTIVE).prefetch_related(
        "items__object"
    )
    for contract in contracts:
        end = contract.end_date()
        debt = contract_balance(contract, today)["debt"]
        for item in contract.items.all():
            obj = item.object
            if obj is None:
                continue
            row = scores.setdefault(obj.pk, {"object": obj, "score": 0, "factors": []})
            if debt > 0:
                row["score"] += 30
                row["factors"].append(f"долг {debt}")
            if end and end < today:
                row["score"] += 25
                row["factors"].append("истёкший договор")
    appeals = PropertyAppeal.objects.filter(
        subsystem=subsystem, object__isnull=False, status__in=(PropertyAppeal.Status.REGISTERED, PropertyAppeal.Status.IN_WORK),
        kind=PropertyAppeal.Kind.COMPLAINT,
    ).select_related("object")
    for appeal in appeals:
        if appeal.object_id is None:
            continue
        row = scores.setdefault(appeal.object_id, {"object": appeal.object, "score": 0, "factors": []})
        row["score"] += 20
        row["factors"].append(f"жалоба {appeal.number}")
    violations = V.objects.filter(
        event__subsystem=subsystem, kind=V.Kind.UNAUTHORIZED,
        status__in=(V.Status.FOUND, V.Status.PRESCRIBED),
    ).select_related("event__object")
    for violation in violations:
        obj = violation.event.object
        if obj is None:
            continue
        row = scores.setdefault(obj.pk, {"object": obj, "score": 0, "factors": []})
        row["score"] += 40
        row["factors"].append("самовольное использование")
    result = sorted(scores.values(), key=lambda r: (-r["score"], r["object"].reg_number))
    return result


def nearby_photos(event: E, lat, lng, meters: int = 150) -> list[ControlPhoto]:
    """Снимки других мероприятий в радиусе (приближённо по координатам)."""
    try:
        lat_f, lng_f = float(lat), float(lng)
    except (TypeError, ValueError):
        return []
    d_lat = meters / 111_000
    cos_lat = max(math.cos(math.radians(lat_f)), 0.2)
    d_lng = meters / (111_000 * cos_lat)
    qs = (
        ControlPhoto.objects.filter(
            lat__gte=lat_f - d_lat, lat__lte=lat_f + d_lat,
            lng__gte=lng_f - d_lng, lng__lte=lng_f + d_lng,
        )
        .exclude(event=event)
        .select_related("event")
        .order_by("-taken_at")[:20]
    )
    return list(qs)
"""Кампании инвентаризации балансодержателей и SLA подразделений."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyObject, PropertyValue
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_ops import (
    PropertyHolderCampaign,
    PropertyHolderCampaignItem,
    PropertyOpsQueue,
)
from delayu.services import property_ops as ops
from delayu.services.property_settlement import GROUPS

H = PropertyHolderCampaign
I = PropertyHolderCampaignItem


class HolderOpsError(ops.PropertyOpsError):
    pass


@transaction.atomic
def open_campaign(subsystem, year: int, deadline: date, user=None) -> H:
    if deadline < timezone.localdate():
        raise HolderOpsError("Срок ответа не может быть в прошлом")
    campaign = H.objects.create(
        subsystem=subsystem, year=year, title=f"Инвентаризация балансодержателей {year} г.",
        deadline=deadline, status=H.Status.OPEN, author=user,
    )
    objects = PropertyObject.objects.filter(
        subsystem=subsystem, status=PropertyObject.Status.ACTIVE, holder__isnull=False,
    ).select_related("holder")
    for obj in objects:
        balance = obj.values.filter(kind=PropertyValue.Kind.BALANCE).order_by("-date").first()
        residual = obj.values.filter(kind=PropertyValue.Kind.RESIDUAL).order_by("-date").first()
        I.objects.get_or_create(
            campaign=campaign, object=obj,
            defaults={
                "holder": obj.holder,
                "balance": balance.amount if balance else None,
                "residual": residual.amount if residual else None,
            },
        )
    return campaign


@transaction.atomic
def record_answer(item: I, *, reported_balance=None, reported_residual=None, note: str = "", user=None) -> I:
    item = I.objects.select_for_update().get(pk=item.pk)
    if item.campaign.status != H.Status.OPEN:
        raise HolderOpsError("Ответ принимается только по открытой кампании")
    item.reported_balance = reported_balance
    item.reported_residual = reported_residual
    item.note = (note or "")[:512]
    item.answered_at = timezone.now()
    tol = Decimal("0.01")
    mismatch = False
    if item.balance is not None and reported_balance is not None and abs(item.balance - reported_balance) > tol:
        mismatch = True
    if item.residual is not None and reported_residual is not None and abs(item.residual - reported_residual) > tol:
        mismatch = True
    if reported_balance is None and reported_residual is None:
        item.status = I.Status.MISSING
    elif mismatch:
        item.status = I.Status.CHANGED
    else:
        item.status = I.Status.CONFIRMED
    item.save(update_fields=[
        "reported_balance", "reported_residual", "note", "answered_at", "status",
    ])
    return item


def scan_missing_answers(subsystem) -> int:
    count = 0
    for campaign in H.objects.filter(subsystem=subsystem, status=H.Status.OPEN):
        overdue = campaign.deadline < timezone.localdate()
        items = campaign.items.filter(status__in=(I.Status.PENDING, I.Status.MISSING))
        for row in items.select_related("object", "holder"):
            if not overdue and row.status != I.Status.MISSING:
                continue
            ops.upsert_item(
                subsystem, PropertyOpsQueue.Kind.HOLDER_INV, f"holder:{campaign.pk}:{row.pk}",
                title=f"Нет ответа: {row.holder}",
                body=f"{row.object.reg_number}, кампания {campaign.year}",
                url=reverse("property-object-detail", args=[row.object_id]),
                object=row.object,
                subject=row.holder,
                due_date=campaign.deadline,
                priority=PropertyOpsQueue.Priority.HIGH if overdue else PropertyOpsQueue.Priority.NORMAL,
            )
            count += 1
    return count


def cost_mismatch_scan(subsystem) -> int:
    count = 0
    tol = Decimal("0.01")
    for campaign in H.objects.filter(subsystem=subsystem, status__in=(H.Status.OPEN, H.Status.CLOSED)):
        for row in campaign.items.exclude(reported_balance__isnull=True, reported_residual__isnull=True):
            mismatches = []
            if row.balance is not None and row.reported_balance is not None and abs(row.balance - row.reported_balance) > tol:
                mismatches.append("балансовая")
            if row.residual is not None and row.reported_residual is not None and abs(row.residual - row.reported_residual) > tol:
                mismatches.append("остаточная")
            if not mismatches:
                continue
            row.status = I.Status.REVIEW
            row.save(update_fields=["status"])
            ops.upsert_item(
                subsystem, PropertyOpsQueue.Kind.COST_MISMATCH, f"cost:{row.pk}",
                title=f"Расхождение стоимости: {row.object.reg_number}",
                body=" / ".join(mismatches),
                url=reverse("property-object-detail", args=[row.object_id]),
                object=row.object,
                subject=row.holder,
                payload={"campaign_id": campaign.pk},
            )
            count += 1
    return count


def department_sla(*, contract: LeaseContract | None = None, object: PropertyObject | None = None) -> str:
    """Заглушка маршрутизации: код подразделения по группе договора или виду объекта."""
    if contract is not None:
        for code, (_, kinds) in GROUPS.items():
            if contract.kind in kinds:
                return {"land": "DIZO", "property": "DGI", "nto": "DTR", "servitude": "DIZO",
                        "sale": "DFIN", "actual": "DGI"}.get(code, "DGI")
    if object is not None:
        if object.kind == PropertyObject.Kind.LAND:
            return "DIZO"
        if object.in_treasury:
            return "DKAZ"
        return "DGI"
    return "DGI"
"""Публикации, задатки, перечень МСП, приватизация, межведомственные пакеты, ЗУ многодетным."""

from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyLegalState, PropertyObject
from delayu.models_property_ops import (
    PropertyInteragencyPacket,
    PropertyOpsQueue,
    PropertyPublication,
    PropertyTradeDeposit,
)
from delayu.models_property_requests import PropertyAppeal
from delayu.models_property_special import LargeFamily
from delayu.models_property_trades import Auction, PrivatizationItem, PrivatizationPlan
from delayu.services import property_families as fam
from delayu.services import property_ops as ops

P = PropertyPublication
D = PropertyTradeDeposit
SMP_AGE_DAYS = 365


class ExtraOpsError(ops.PropertyOpsError):
    pass


def scan_publications(subsystem, today: date | None = None) -> int:
    today = today or timezone.localdate()
    count = 0
    for pub in P.objects.filter(subsystem=subsystem, status=P.Status.PLANNED, due_date__lte=today):
        pub.status = P.Status.OVERDUE
        pub.save(update_fields=["status"])
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.PUBLICATION, f"pub:{pub.pk}",
            title=f"Публикация просрочена: {pub.title}",
            body=f"Срок {pub.due_date:%d.%m.%Y}",
            url=pub.url or reverse("property-auctions"),
            due_date=pub.due_date,
            priority=PropertyOpsQueue.Priority.HIGH,
        )
        count += 1
    upcoming = P.objects.filter(subsystem=subsystem, status=P.Status.PLANNED, due_date__gt=today,
                                due_date__lte=today + timedelta(days=7))
    for pub in upcoming:
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.PUBLICATION, f"pub:soon:{pub.pk}",
            title=f"Скоро публикация: {pub.title}",
            body=f"Срок {pub.due_date:%d.%m.%Y}",
            url=pub.url or reverse("property-auctions"),
            due_date=pub.due_date,
        )
        count += 1
    return count


@transaction.atomic
def mark_published(pub: P, *, day: date, url: str = "") -> P:
    if pub.status in (P.Status.DONE, P.Status.CANCELLED):
        raise ExtraOpsError("Публикация уже закрыта")
    pub.status = P.Status.DONE
    pub.published_at = day
    if url:
        pub.url = url[:255]
    pub.save(update_fields=["status", "published_at", "url"])
    PropertyOpsQueue.objects.filter(subsystem=pub.subsystem, fingerprint__startswith=f"pub:{pub.pk}").update(
        status=PropertyOpsQueue.Status.DONE, resolution="Опубликовано",
    )
    return pub


@transaction.atomic
def deposit_receive(subsystem, trade: Auction, *, applicant_name: str, amount, received_at: date, user=None,
                    payment=None) -> D:
    if amount <= 0:
        raise ExtraOpsError("Сумма задатка должна быть больше нуля")
    return D.objects.create(
        subsystem=subsystem, trade=trade, applicant_name=applicant_name[:255], amount=amount,
        received_at=received_at, payment=payment, status=D.Status.RECEIVED, author=user,
    )


@transaction.atomic
def deposit_return(deposit: D, *, day: date, note: str = "", user=None) -> D:
    deposit = D.objects.select_for_update().get(pk=deposit.pk)
    if deposit.status != D.Status.RECEIVED:
        raise ExtraOpsError("Возврат возможен только по поступившему задатку")
    deposit.status = D.Status.RETURNED
    deposit.closed_at = day
    deposit.note = note[:512]
    deposit.author = user or deposit.author
    deposit.save(update_fields=["status", "closed_at", "note", "author"])
    return deposit


@transaction.atomic
def deposit_keep(deposit: D, *, day: date, note: str = "", user=None) -> D:
    deposit = D.objects.select_for_update().get(pk=deposit.pk)
    if deposit.status != D.Status.RECEIVED:
        raise ExtraOpsError("Удержание возможно только по поступившему задатку")
    deposit.status = D.Status.KEPT
    deposit.closed_at = day
    deposit.note = note[:512]
    deposit.save(update_fields=["status", "closed_at", "note"])
    return deposit


def scan_smp_review(subsystem, today: date | None = None) -> int:
    today = today or timezone.localdate()
    threshold = today - timedelta(days=SMP_AGE_DAYS)
    count = 0
    states = PropertyLegalState.objects.filter(
        object__subsystem=subsystem, kind=PropertyLegalState.Kind.SMP_LIST, date_to__isnull=True, date_from__lte=threshold,
    ).select_related("object")
    for state in states:
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.SMP_REVIEW, f"smp:{state.object_id}",
            title=f"Пересмотр перечня МСП: {state.object.reg_number}",
            body=f"В перечне с {state.date_from:%d.%m.%Y}",
            url=reverse("property-object-detail", args=[state.object_id]),
            object=state.object,
            due_date=today + timedelta(days=30),
        )
        count += 1
    return count


def scan_appeal_sla(subsystem, today: date | None = None) -> int:
    today = today or timezone.localdate()
    count = 0
    qs = PropertyAppeal.objects.filter(
        subsystem=subsystem, status__in=(PropertyAppeal.Status.REGISTERED, PropertyAppeal.Status.IN_WORK),
        deadline__lt=today,
    )
    for appeal in qs:
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.APPEAL_SLA, f"appeal:{appeal.pk}",
            title=f"Просрочен ответ: {appeal.number}",
            body=appeal.summary[:300],
            url=reverse("property-appeal-detail", args=[appeal.pk]),
            due_date=appeal.deadline,
            priority=PropertyOpsQueue.Priority.URGENT,
        )
        count += 1
    return count


def privatization_progress(plan: PrivatizationPlan) -> dict:
    items = plan.items.all()
    by_status = {}
    for code, _ in PrivatizationItem.Status.choices:
        by_status[code] = items.filter(status=code).count()
    sold = items.filter(status=PrivatizationItem.Status.SOLD)
    return {
        "plan": plan,
        "total": items.count(),
        "by_status": by_status,
        "sold_count": sold.count(),
        "sold_sum": sum((i.sale_price or 0) for i in sold),
        "in_progress": items.filter(status=PrivatizationItem.Status.IN_PROGRESS).count(),
    }


@transaction.atomic
def start_interagency_packet(subsystem, *, kind: str, title: str, user=None, object=None, subject=None,
                             prev_case=None, special_case=None) -> PropertyInteragencyPacket:
    packet = PropertyInteragencyPacket.objects.create(
        subsystem=subsystem, kind=kind, title=title, object=object, subject=subject,
        prev_case=prev_case, special_case=special_case, author=user,
        requests=[{"sent_at": timezone.now().isoformat(), "service": "egrn_stub", "status": "sent"}],
    )
    ops.upsert_item(
        subsystem, PropertyOpsQueue.Kind.INTERAGENCY, f"inter:{packet.pk}",
        title=title[:255],
        body=packet.get_kind_display(),
        url=packet.case_url or "",
        object=object,
        subject=subject,
        payload={"packet_id": packet.pk},
    )
    return packet


@transaction.atomic
def poll_interagency_updates(packet: PropertyInteragencyPacket) -> PropertyInteragencyPacket:
    if packet.status != PropertyInteragencyPacket.Status.OPEN:
        raise ExtraOpsError("Обновляются только пакеты в работе")
    from delayu.services import property_egrn, property_egrul

    requests = list(packet.requests or [])
    if packet.subject_id:
        try:
            ex = property_egrul.request(packet.subject, author=packet.author)
            requests.append({"at": timezone.now().isoformat(), "service": "egrul", "exchange_id": ex.pk,
                             "status": ex.status})
        except Exception as exc:
            requests.append({"at": timezone.now().isoformat(), "service": "egrul", "error": str(exc)[:200]})
    if packet.object_id and packet.object.cadastral_number:
        try:
            ex = property_egrn.request_extract(packet.object, author=packet.author)
            requests.append({"at": timezone.now().isoformat(), "service": "egrn", "exchange_id": ex.pk,
                             "status": ex.status})
        except Exception as exc:
            requests.append({"at": timezone.now().isoformat(), "service": "egrn", "error": str(exc)[:200]})
    packet.requests = requests
    packet.save(update_fields=["requests"])
    return packet


def family_land_match(family: LargeFamily, *, day: date | None = None) -> list[PropertyObject]:
    day = day or timezone.localdate()
    plots = fam.fund(family.subsystem, day)
    return list(plots.order_by("area", "reg_number")[:20])


def scan_family_match(subsystem, today: date | None = None) -> int:
    """Семьи в очереди без участка при наличии свободного фонда → задача подбора."""
    today = today or timezone.localdate()
    count = 0
    families = LargeFamily.objects.filter(subsystem=subsystem, status=LargeFamily.Status.QUEUED, plot__isnull=True)
    fund_count = fam.fund(subsystem, today).count()
    if fund_count == 0:
        return 0
    for family in families[:50]:
        matches = family_land_match(family, day=today)
        if not matches:
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.FAMILY_MATCH, f"family:{family.pk}",
            title=f"Подбор ЗУ: {family.applicant}",
            body=f"Очередь № {family.queue_number}, кандидатов: {len(matches)}",
            url=reverse("property-family-detail", args=[family.pk]),
            due_date=today + timedelta(days=14),
            priority=PropertyOpsQueue.Priority.NORMAL,
            payload={"family_id": family.pk, "plot_ids": [p.pk for p in matches[:5]]},
        )
        count += 1
    return count
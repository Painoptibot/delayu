"""Очередь по взысканию: наблюдение за банкротством, ФССП, реструктуризация, хронология, претензионный порядок."""

from __future__ import annotations

from datetime import date

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertySubject
from delayu.models_property_claims import Claim, Enforcement, Lawsuit, Restructuring
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_control import ControlEvent
from delayu.models_property_ops import PropertyOpsQueue, PropertySubjectWatch
from delayu.models_property_requests import PropertyAppeal
from delayu.services import property_ops as ops
from delayu.services.property_claims import ClaimError

W = PropertySubjectWatch


class LegalOpsError(ops.PropertyOpsError):
    pass


@transaction.atomic
def set_watch(subsystem, subject: PropertySubject, *, user=None, **fields) -> W:
    if W.objects.filter(subsystem=subsystem, subject=subject, status=W.Status.ACTIVE).exists():
        raise LegalOpsError("По субъекту уже действует наблюдение")
    started = fields.pop("started_at", None) or timezone.localdate()
    watch = W.objects.create(
        subsystem=subsystem, subject=subject, kind=fields.get("kind", W.Kind.BANKRUPTCY),
        started_at=started, author=user, **{k: v for k, v in fields.items() if k != "kind"},
    )
    if watch.kind == W.Kind.BANKRUPTCY:
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.BANKRUPTCY, f"bnkr:{subject.pk}:{watch.pk}",
            title=f"Банкротство: {subject.name}",
            body=watch.case_number or watch.note or "Зарегистрировано наблюдение",
            url=reverse("property-subject-detail", args=[subject.pk]) if _url_subject() else "",
            subject=subject,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"watch_id": watch.pk},
        )
    return watch


def _url_subject():
    try:
        reverse("property-subject-detail", args=[1])
        return True
    except Exception:
        return False


@transaction.atomic
def clear_watch(watch: W, *, day: date | None = None, user=None) -> W:
    watch = W.objects.select_for_update().get(pk=watch.pk)
    if watch.status == W.Status.CLOSED:
        raise LegalOpsError("Наблюдение уже снято")
    watch.status = W.Status.CLOSED
    watch.closed_at = day or timezone.localdate()
    watch.save(update_fields=["status", "closed_at"])
    PropertyOpsQueue.objects.filter(
        subsystem=watch.subsystem, kind=PropertyOpsQueue.Kind.BANKRUPTCY,
        fingerprint__startswith=f"bnkr:{watch.subject_id}:",
        status__in=(PropertyOpsQueue.Status.OPEN, PropertyOpsQueue.Status.IN_PROGRESS),
    ).update(status=PropertyOpsQueue.Status.DONE, resolution="Наблюдение снято")
    return watch


def claims_allowed(subject: PropertySubject) -> bool:
    return not subject.watches.filter(status=W.Status.ACTIVE, stop_claims=True).exists()


def scan_bankruptcy(subsystem) -> int:
    """Активные наблюдения по банкротству → задачи в очереди."""
    count = 0
    qs = W.objects.filter(subsystem=subsystem, status=W.Status.ACTIVE, kind=W.Kind.BANKRUPTCY).select_related("subject")
    for watch in qs:
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.BANKRUPTCY, f"bnkr:{watch.subject_id}:{watch.pk}",
            title=f"Банкротство: {watch.subject.name}",
            body=watch.case_number or watch.note or "Действует наблюдение",
            url=reverse("property-ops-legal-case", args=[watch.subject_id]),
            subject=watch.subject,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"watch_id": watch.pk},
        )
        count += 1
    return count


def scan_fssp(subsystem) -> int:
    count = 0
    qs = Enforcement.objects.filter(lawsuit__subsystem=subsystem).exclude(status=Enforcement.Status.FINISHED)
    for enf in qs.select_related("lawsuit", "lawsuit__contract", "lawsuit__defendant"):
        contract = enf.lawsuit.contract
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.FSSP, f"fssp:{enf.pk}",
            title=f"ИП {enf.ip_number or enf.writ_number}",
            body=f"Договор {contract.number}, статус: {enf.get_status_display()}",
            url=reverse("property-lawsuit-detail", args=[enf.lawsuit_id]),
            contract=contract,
            subject=enf.lawsuit.defendant,
            due_date=enf.ip_started_at or enf.sent_at,
            payload={"enforcement_id": enf.pk},
        )
        count += 1
    return count


def scan_restr_breaks(subsystem, today: date | None = None) -> int:
    from delayu.services.property_claims import restructuring_progress

    today = today or timezone.localdate()
    count = 0
    for r in Restructuring.objects.filter(subsystem=subsystem, status=Restructuring.Status.ACTIVE):
        rows = restructuring_progress(r, today)
        if not any(row["late"] for row in rows):
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.RESTR_BREAK, f"restr:{r.pk}",
            title=f"Срыв графика: {r.number}",
            body=f"Договор {r.contract.number}",
            url=reverse("property-contract-detail", args=[r.contract_id]) + "?tab=claims",
            contract=r.contract,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"restructuring_id": r.pk},
        )
        count += 1
    for r in Restructuring.objects.filter(subsystem=subsystem, status=Restructuring.Status.VIOLATED):
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.RESTR_BREAK, f"restr:v:{r.pk}",
            title=f"График нарушен: {r.number}",
            body=f"Договор {r.contract.number}, с {r.violated_at:%d.%m.%Y}" if r.violated_at else "",
            url=reverse("property-contract-detail", args=[r.contract_id]) + "?tab=claims",
            contract=r.contract,
            priority=PropertyOpsQueue.Priority.URGENT,
        )
        count += 1
    return count


def legal_timeline(subject: PropertySubject) -> list[dict]:
    """Сводная хронология по контрагенту."""
    events: list[dict] = []
    for contract in LeaseContract.objects.filter(tenant=subject).order_by("signed_at"):
        events.append({"date": contract.signed_at, "kind": "contract", "title": f"Договор {contract.number}",
                       "url": reverse("property-contract-detail", args=[contract.pk])})
    for claim in Claim.objects.filter(tenant=subject).order_by("date"):
        events.append({"date": claim.date, "kind": "claim", "title": f"Претензия {claim.number}",
                       "url": reverse("property-claim-detail", args=[claim.pk]) if _claim_url() else ""})
    for suit in Lawsuit.objects.filter(defendant=subject).order_by("on_date"):
        events.append({"date": suit.on_date, "kind": "lawsuit", "title": f"Иск {suit.number}",
                       "url": reverse("property-lawsuit-detail", args=[suit.pk])})
    for event in ControlEvent.objects.filter(subject=subject).order_by("date_from"):
        events.append({"date": event.date_from, "kind": "control", "title": event.number,
                       "url": reverse("property-control-detail", args=[event.pk])})
    for appeal in PropertyAppeal.objects.filter(applicant=subject).order_by("received_at"):
        events.append({"date": appeal.received_at, "kind": "appeal", "title": appeal.number,
                       "url": reverse("property-appeal-detail", args=[appeal.pk])})
    events.sort(key=lambda row: row["date"])
    return events


def _claim_url():
    try:
        reverse("property-claim-detail", args=[1])
        return True
    except Exception:
        return False


def claim_gate(claim: Claim | None = None, *, contract: LeaseContract | None = None) -> None:
    """Проверка претензионного порядка перед иском (как при подготовке иска)."""
    contract = contract or (claim.contract if claim else None)
    if contract is None:
        raise LegalOpsError("Укажите договор или претензию")
    business = contract.tenant.kind in (PropertySubject.Kind.LEGAL, PropertySubject.Kind.ENTREPRENEUR)
    if not business:
        return
    if claim is None:
        claim = contract.claims.exclude(status=Claim.Status.CANCELLED).filter(sent_at__isnull=False).order_by("-date").first()
    if claim is None:
        raise ClaimError("Для спора с организацией или ИП обязателен претензионный порядок: сначала направьте претензию")
    if claim.sent_at is None or claim.status == Claim.Status.CANCELLED:
        raise ClaimError(f"Претензия № {claim.number} не направлена должнику")
    if claim.status in Claim.WAITING and claim.due_date and claim.due_date >= timezone.localdate():
        raise ClaimError(f"Срок ответа на претензию № {claim.number} истекает {claim.due_date:%d.%m.%Y}")
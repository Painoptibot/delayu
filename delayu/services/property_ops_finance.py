"""Очередь по договорам и платежам: пробелы, фактическое пользование, потерянные платежи, план доходов."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.urls import reverse
from django.utils import timezone

from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.models_property_ops import (
    PropertyOpsQueue,
    PropertyRevenuePlan,
    PropertyRevenuePlanLine,
    PropertySubjectWatch,
)
from delayu.models_property_payments import PaymentAllocation
from delayu.services import property_ops as ops
from delayu.services.property_payments import settings_for, unallocated

C = LeaseContract
GAP_MONTHS = 3


class FinanceOpsError(ops.PropertyOpsError):
    pass


def scan_contract_gaps(subsystem, today: date) -> int:
    """Истёкшие договоры в статусе «действует», давно без начислений, договор без обязательства."""
    count = 0
    threshold = today - timedelta(days=GAP_MONTHS * 31)
    contracts = LeaseContract.objects.filter(subsystem=subsystem, status=C.Status.ACTIVE).select_related("tenant")
    for contract in contracts:
        reasons = []
        end = contract.end_date()
        if end and end < today:
            reasons.append(f"срок договора истёк {end:%d.%m.%Y}")
        if not contract.obligations.exists() and contract.kind not in (C.Kind.FREE_USE,):
            reasons.append("нет финансового обязательства")
        last_accrual = contract.accruals.aggregate(d=Max("due_date"))["d"]
        if contract.kind not in (C.Kind.FREE_USE, C.Kind.ACTUAL_USE) and (last_accrual is None or last_accrual < threshold):
            reasons.append("нет начислений более трёх месяцев")
        if not reasons:
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.CONTRACT_GAP, f"gap:{contract.pk}",
            title=f"Договор {contract.number}: {reasons[0]}",
            body="; ".join(reasons),
            url=reverse("property-contract-detail", args=[contract.pk]),
            contract=contract,
            due_date=end or today,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"reasons": reasons},
        )
        count += 1
    return count


def scan_actual_use(subsystem, today: date | None = None) -> int:
    """Истёкшие/расторгнутые договоры аренды без перевода в фактическое пользование."""
    today = today or timezone.localdate()
    count = 0
    qs = LeaseContract.objects.filter(
        subsystem=subsystem,
        status__in=(C.Status.EXPIRED, C.Status.TERMINATED),
        kind__in=(C.Kind.LEASE_TREASURY, C.Kind.LEASE_HOLDER, C.Kind.LEASE_LAND_MO, C.Kind.LEASE_LAND_UNDIV),
    ).select_related("tenant")
    for contract in qs:
        end = contract.end_date()
        if end and end > today - timedelta(days=14):
            continue
        if LeaseContract.objects.filter(
            subsystem=subsystem, tenant=contract.tenant, kind=C.Kind.ACTUAL_USE, status=C.Status.ACTIVE,
        ).exists():
            continue
        propose_actual_use(contract, day=today)
        count += 1
    return count


@transaction.atomic
def propose_actual_use(contract: LeaseContract, *, user=None, day: date | None = None) -> LeaseContract | PropertyOpsQueue:
    """Переводит договор в фактическое пользование или ставит задачу в очередь."""
    day = day or timezone.localdate()
    if contract.status not in (C.Status.ACTIVE, C.Status.EXPIRED, C.Status.TERMINATED):
        raise FinanceOpsError("Фактическое пользование оформляется по завершённому или проблемному договору")
    if contract.kind == C.Kind.ACTUAL_USE:
        existing = PropertyOpsQueue.objects.filter(
            subsystem=contract.subsystem, kind=PropertyOpsQueue.Kind.ACTUAL_USE, contract=contract,
            status__in=(PropertyOpsQueue.Status.OPEN, PropertyOpsQueue.Status.IN_PROGRESS),
        ).first()
        if existing:
            return existing
    item = contract.items.select_related("object").first()
    body = f"Контрагент {contract.tenant}; основание — прекращение договора {contract.number}"
    return ops.upsert_item(
        contract.subsystem, PropertyOpsQueue.Kind.ACTUAL_USE, f"actual:{contract.pk}",
        title=f"Фактическое пользование: {contract.tenant}",
        body=body,
        url=reverse("property-contract-detail", args=[contract.pk]),
        contract=contract,
        object=item.object if item else None,
        subject=contract.tenant,
        due_date=day + timedelta(days=30),
        payload={"source_contract_id": contract.pk},
    )


def scan_lost_payments(subsystem) -> int:
    """Неразнесённые платежи с КБК/ОКТМО, не совпадающими с настройками контура."""
    settings = settings_for(subsystem)
    cfg = getattr(subsystem, "property_integration_settings", None)
    expect_kbk = (cfg.gisgmp_kbk if cfg else "") or ""
    expect_oktmo = settings.default_oktmo or ""
    count = 0
    for payment in unallocated(subsystem).iterator():
        bad = []
        if expect_kbk and payment.kbk and payment.kbk != expect_kbk:
            bad.append(f"КБК {payment.kbk}")
        if expect_oktmo and payment.oktmo and payment.oktmo != expect_oktmo:
            bad.append(f"ОКТМО {payment.oktmo}")
        if not bad:
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.LOST_PAYMENT, f"pay:{payment.pk}",
            title=f"Платёж {payment.amount} руб. от {payment.date:%d.%m.%Y}",
            body="Не совпадает с настройками: " + ", ".join(bad),
            url=reverse("property-payment-detail", args=[payment.pk]),
            payment=payment,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"mismatch": bad},
        )
        count += 1
    return count


def scan_indexation_due(subsystem, today: date) -> int:
    """Договоры, у которых наступила годовая дата индексации (месяц заключения)."""
    count = 0
    window_end = today + timedelta(days=21)
    contracts = LeaseContract.objects.filter(
        subsystem=subsystem, status=C.Status.ACTIVE,
        kind__in=[C.Kind.LEASE_TREASURY, C.Kind.LEASE_HOLDER, C.Kind.LEASE_LAND_MO, C.Kind.LEASE_LAND_UNDIV],
    ).select_related("tenant")
    for contract in contracts:
        anchor = date(today.year, contract.date_from.month, min(contract.date_from.day, 28))
        if not (today <= anchor <= window_end):
            continue
        if PropertySubjectWatch.objects.filter(
            subsystem=subsystem, subject=contract.tenant, status=PropertySubjectWatch.Status.ACTIVE, stop_indexation=True,
        ).exists():
            continue
        ops.upsert_item(
            subsystem, PropertyOpsQueue.Kind.INDEXATION, f"index:{contract.pk}:{today.year}",
            title=f"Индексация: договор {contract.number}",
            body=f"Подготовьте уведомление об изменении платы к {anchor:%d.%m.%Y}",
            url=reverse("property-contract-detail", args=[contract.pk]),
            contract=contract,
            due_date=anchor,
            payload={"anchor": anchor.isoformat()},
        )
        count += 1
    return count


def revenue_fact(plan_or_subsystem, year: int) -> dict:
    """Факт начислений и оплат по месяцам года (по договорам контура)."""
    if isinstance(plan_or_subsystem, PropertyRevenuePlan):
        subsystem = plan_or_subsystem.subsystem
    else:
        subsystem = plan_or_subsystem
    start, end = date(year, 1, 1), date(year, 12, 31)
    months = {m: {"accrued": Decimal(0), "paid": Decimal(0)} for m in range(1, 13)}
    accruals = PropertyAccrual.objects.filter(
        contract__subsystem=subsystem, due_date__range=(start, end),
        kind__in=PropertyAccrual.DEBT_KINDS,
    )
    for acc in accruals:
        months[acc.due_date.month]["accrued"] += acc.amount
    allocs = PaymentAllocation.objects.filter(
        contract__subsystem=subsystem, payment__date__range=(start, end), cancelled_at__isnull=True,
    )
    for alloc in allocs:
        months[alloc.payment.date.month]["paid"] += alloc.amount
    totals = {
        "accrued": sum(v["accrued"] for v in months.values()),
        "paid": sum(v["paid"] for v in months.values()),
    }
    return {"year": year, "months": months, "totals": totals}


@transaction.atomic
def create_plan(subsystem, year: int, lines: list[dict], user=None) -> PropertyRevenuePlan:
    if not lines:
        raise FinanceOpsError("Добавьте хотя бы одну строку плана")
    plan, _ = PropertyRevenuePlan.objects.update_or_create(
        subsystem=subsystem, year=year,
        defaults={"title": f"План неналоговых доходов на {year} г.", "author": user, "approved": False},
    )
    plan.lines.all().delete()
    for row in lines:
        PropertyRevenuePlanLine.objects.create(
            plan=plan,
            group=row.get("group", "")[:32],
            kbk=row.get("kbk", "")[:20],
            label=row.get("label", "Статья")[:255],
            amount=Decimal(str(row.get("amount", 0))),
            months=row.get("months") or [],
        )
    return plan
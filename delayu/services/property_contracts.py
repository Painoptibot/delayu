"""Договоры: создание, активация, дополнительные соглашения, прекращение, контроль сроков."""

from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from delayu.models_property import PropertyCounter
from delayu.models_property_contracts import (
    FinancialObligation,
    LeaseAgreement,
    LeaseContract,
    LeaseContractObject,
    ObligationTerms,
    PropertyAccrual,
)
from delayu.services.property_accrual import recalc, terms_on

C = LeaseContract
NUMBER_PREFIX = {
    C.Kind.LEASE_TREASURY: "А",
    C.Kind.LEASE_HOLDER: "А",
    C.Kind.LEASE_LAND_MO: "З",
    C.Kind.LEASE_LAND_UNDIV: "З",
    C.Kind.FREE_USE: "БП",
    C.Kind.SERVITUDE: "С",
    C.Kind.SALE_INSTALLMENT: "КП",
    C.Kind.NTO: "НТО",
    C.Kind.ACTUAL_USE: "ФП",
}
OBLIGATION_KIND = {
    C.Kind.SERVITUDE: FinancialObligation.Kind.SERVITUDE,
    C.Kind.SALE_INSTALLMENT: FinancialObligation.Kind.SALE,
    C.Kind.NTO: FinancialObligation.Kind.NTO,
    C.Kind.ACTUAL_USE: FinancialObligation.Kind.UNJUST,
}
ENDING_SOON_DAYS = 30


class ContractError(ValueError):
    pass


def next_contract_number(subsystem, kind: str, year: int) -> str:
    prefix = NUMBER_PREFIX.get(kind, "Д")
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(
            subsystem=subsystem, key=f"contract:{prefix}:{year}"
        )
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"{prefix}-{year}-{counter.value:04d}"


@transaction.atomic
def create_contract(subsystem, *, fields: dict, items: list[dict], obligation: dict | None, params: dict | None,
                    user=None) -> LeaseContract:
    """fields — реквизиты договора; items — [{"object", "area", "purpose"}]; obligation — условия платы."""
    if not fields.get("number"):
        fields["number"] = next_contract_number(subsystem, fields["kind"], fields["signed_at"].year)
    contract = LeaseContract.objects.create(subsystem=subsystem, created_by=user, **fields)
    for item in items:
        LeaseContractObject.objects.create(contract=contract, **item)
    if obligation is not None and contract.kind != C.Kind.FREE_USE:
        ob = FinancialObligation.objects.create(
            contract=contract, kind=OBLIGATION_KIND.get(contract.kind, FinancialObligation.Kind.RENT),
            date_from=obligation.pop("date_from", None) or contract.date_from, **obligation,
        )
        if contract.kind != C.Kind.SALE_INSTALLMENT:
            ObligationTerms.objects.create(obligation=ob, valid_from=ob.date_from, params=params or {}, author=user,
                                           note="Условия при заключении")
    return contract


def activate(contract: LeaseContract) -> LeaseContract:
    if contract.status != C.Status.DRAFT:
        raise ContractError("Активировать можно только проект договора")
    contract.status = C.Status.ACTIVE
    contract.save(update_fields=["status", "updated_at"])
    return contract


@transaction.atomic
def add_agreement(contract: LeaseContract, *, number: str, signed_at: date, effective_from: date, description: str,
                  params: dict, date_to: date | None = None, user=None) -> tuple[LeaseAgreement, list[PropertyAccrual]]:
    """ДС: новые значения параметров с даты вступления; уже начисленные периоды пересчитываются корректировками."""
    if effective_from < contract.date_from:
        raise ContractError("ДС не может вступать в силу раньше начала договора")
    if contract.status not in (C.Status.ACTIVE, C.Status.DRAFT):
        raise ContractError("ДС оформляется только к действующему договору")
    agreement = LeaseAgreement.objects.create(
        contract=contract, number=number, signed_at=signed_at, effective_from=effective_from,
        description=description, author=user,
    )
    adjustments = []
    if date_to and date_to != contract.date_to:
        contract.date_to = date_to
        contract.save(update_fields=["date_to", "updated_at"])
    for ob in contract.obligations.filter(schedule__isnull=True).distinct():
        changed = {k: v for k, v in params.items() if v not in (None, "")}
        if changed:
            current = terms_on(ob, effective_from)
            ObligationTerms.objects.update_or_create(
                obligation=ob, valid_from=effective_from,
                defaults={"params": {**current, **changed}, "agreement": agreement, "author": user,
                          "note": f"{agreement}"},
            )
        if changed or date_to:
            adjustments += recalc(ob, min(effective_from, date_to or effective_from), reason=str(agreement), user=user)
    return agreement, adjustments


@transaction.atomic
def terminate(contract: LeaseContract, *, day: date, reason: str, user=None) -> list[PropertyAccrual]:
    if contract.status not in (C.Status.ACTIVE, C.Status.DRAFT):
        raise ContractError("Договор уже прекращён")
    if day < contract.date_from:
        raise ContractError("Дата прекращения раньше начала договора")
    contract.status = C.Status.TERMINATED
    contract.terminated_at = day
    contract.termination_reason = reason
    contract.save(update_fields=["status", "terminated_at", "termination_reason", "updated_at"])
    adjustments = []
    for ob in contract.obligations.filter(schedule__isnull=True).distinct():
        adjustments += recalc(ob, day, reason=f"Прекращение договора с {day:%d.%m.%Y}", user=user)
    return adjustments


def expire_contracts(subsystem, today: date | None = None) -> int:
    today = today or timezone.localdate()
    return LeaseContract.objects.filter(subsystem=subsystem, status=C.Status.ACTIVE, date_to__lt=today).update(
        status=C.Status.EXPIRED
    )


def ending_soon(subsystem, today: date | None = None, days: int = ENDING_SOON_DAYS):
    today = today or timezone.localdate()
    return LeaseContract.objects.filter(
        subsystem=subsystem, status=C.Status.ACTIVE, date_to__gte=today, date_to__lte=today + timedelta(days=days)
    )


def param_specs(method) -> list[dict]:
    """Параметры договора, которые запрашиваются при заключении и в ДС."""
    if method is None:
        return [{"code": "annual_amount", "label": "Годовой размер платы, руб."}]
    return [p for p in method.contract_params or [] if p.get("code")]


def contracts_xlsx(queryset) -> bytes:
    import io

    from openpyxl import Workbook

    from delayu.services.property_debt import contract_balance

    wb = Workbook()
    ws = wb.active
    ws.title = "Договоры"
    ws.append(["Номер", "Дата", "Вид", "Статус", "Контрагент", "ИНН", "С", "По", "Прекращён", "Объекты",
               "Начислено", "Оплачено", "Долг", "Пени"])
    for c in queryset.select_related("tenant").prefetch_related("items__object", "obligations"):
        bal = contract_balance(c)
        ws.append([
            c.number, c.signed_at, c.get_kind_display(), c.get_status_display(), c.tenant.name, c.tenant.inn,
            c.date_from, c.date_to, c.terminated_at, "; ".join(str(i.object) for i in c.items.all()),
            bal["accrued"], bal["paid"], bal["debt"], bal["penalty"],
        ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def contracts_for_object(obj):
    return LeaseContract.objects.filter(Q(items__object=obj)).distinct().order_by("-signed_at")


def check_deadlines(subsystem, today: date | None = None) -> dict:
    """Уведомления сотрудникам с правом на договоры: окончание договора и просроченные платежи."""
    from delayu.models import Notification, SubsystemMembership
    from delayu.services.access import membership_can
    from delayu.services.property_debt import overdue_by_contract

    today = today or timezone.localdate()
    expired = expire_contracts(subsystem, today)
    recipients = [
        m.user for m in SubsystemMembership.objects.filter(subsystem=subsystem).select_related("user", "role")
        if m.user.is_active and membership_can(m, "P03", "change")
    ]
    messages = []
    for contract in ending_soon(subsystem, today):
        messages.append((f"Договор {contract} истекает {contract.date_to:%d.%m.%Y}", contract))
    for contract, amount in overdue_by_contract(subsystem, today):
        messages.append((f"Просрочка по договору {contract}: {amount} руб.", contract))
    sent = 0
    for title, contract in messages:
        link = f"/property/contracts/{contract.pk}/"
        for user in recipients:
            exists = Notification.objects.filter(
                user=user, subsystem=subsystem, title=title[:255], created_at__date=timezone.localdate()
            ).exists()
            if not exists:
                Notification.objects.create(user=user, subsystem=subsystem, title=title[:255], body=title, link=link,
                                            level=Notification.Level.WARNING)
                sent += 1
    return {"expired": expired, "messages": len(messages), "sent": sent}

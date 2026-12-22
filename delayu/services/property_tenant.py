"""P17. Кабинет арендатора: привязка к арендатору, договоры, начисления и оплаты, квитанция, акт сверки, обращения.

Привязка — по ИНН и номеру действующего договора, подтверждает департамент. Сотрудники организации-арендатора,
заведённой в платформе, видят её договоры без заявки (как в кабинете балансодержателя).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from delayu.models_property import PropertySubject
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_requests import PropertyAppeal, TenantAccess
from delayu.services import property_appeals as ap
from delayu.services import property_casework as cw
from delayu.services.property_debt import balances_by_contract

T = TenantAccess
VISIBLE = (LeaseContract.Status.ACTIVE, LeaseContract.Status.TERMINATED, LeaseContract.Status.EXPIRED)


class TenantError(cw.CaseError):
    pass


def tenant_subjects(subsystem, user, membership=None):
    cond = Q(tenant_accesses__user=user, tenant_accesses__status=T.Status.ACTIVE)
    if membership is not None and membership.organization_id:
        cond |= Q(organization_id=membership.organization_id)
    return PropertySubject.objects.filter(subsystem=subsystem, is_active=True).filter(cond).distinct()


def contracts_qs(subsystem, subjects):
    return (LeaseContract.objects.filter(subsystem=subsystem, tenant__in=subjects, status__in=VISIBLE)
            .select_related("tenant").order_by("-signed_at", "number"))


def overview(subsystem, subjects, on_date: date | None = None) -> list[dict]:
    on_date = on_date or timezone.localdate()
    contracts = list(contracts_qs(subsystem, subjects))
    balances = balances_by_contract(contracts, on_date)
    zero = dict.fromkeys(("accrued", "paid", "debt", "penalty_debt"), Decimal(0))
    return [{"contract": c, "balance": balances.get(c.pk, zero)} for c in contracts]


@transaction.atomic
def request_access(subsystem, user, *, inn: str, contract_number: str, via_esia: bool = False) -> TenantAccess:
    inn, contract_number = (inn or "").strip(), (contract_number or "").strip()
    if not inn or not contract_number:
        raise TenantError("Укажите ИНН арендатора и номер договора")
    contract = (LeaseContract.objects.filter(subsystem=subsystem, number=contract_number, tenant__inn=inn)
                .select_related("tenant").first())
    if contract is None:
        raise TenantError("Договор с таким номером и ИНН арендатора не найден")
    access, created = T.objects.get_or_create(
        subsystem=subsystem, user=user, subject=contract.tenant,
        defaults={"evidence": f"договор {contract.number}", "via_esia": via_esia},
    )
    if not created:
        if access.status == T.Status.ACTIVE:
            raise TenantError("Доступ к этому арендатору уже предоставлен")
        if access.status == T.Status.PENDING:
            raise TenantError("Заявка уже на проверке")
        access.status, access.evidence, access.via_esia = T.Status.PENDING, f"договор {contract.number}", via_esia
        access.decided_at = access.decided_by = None
        access.note = ""
        access.save()
    return access


def _decide(access: TenantAccess, status: str, user, note: str = "") -> TenantAccess:
    access.status, access.decided_by, access.decided_at, access.note = status, user, timezone.now(), note
    access.save(update_fields=["status", "decided_by", "decided_at", "note"])
    return access


def approve(access: TenantAccess, *, user) -> TenantAccess:
    if access.status != T.Status.PENDING:
        raise TenantError("Заявка уже рассмотрена")
    return _decide(access, T.Status.ACTIVE, user)


def reject(access: TenantAccess, *, user, note: str) -> TenantAccess:
    if access.status != T.Status.PENDING:
        raise TenantError("Заявка уже рассмотрена")
    if not note:
        raise TenantError("Укажите причину отказа")
    return _decide(access, T.Status.REJECTED, user, note)


def revoke(access: TenantAccess, *, user, note: str = "") -> TenantAccess:
    if access.status != T.Status.ACTIVE:
        raise TenantError("Доступ не действует")
    return _decide(access, T.Status.REVOKED, user, note)


def ask(subsystem, user, *, subject: PropertySubject, contract: LeaseContract | None, summary: str,
        kind: str = PropertyAppeal.Kind.TENANT) -> PropertyAppeal:
    if contract is not None and contract.tenant_id != subject.pk:
        raise TenantError("Договор другого арендатора")
    if kind not in (PropertyAppeal.Kind.TENANT, PropertyAppeal.Kind.EXTRACT, PropertyAppeal.Kind.BUYOUT):
        raise TenantError("Этот вид обращения подаётся через ЕПГУ или в департамент")
    link = contract.items.select_related("object").first() if contract is not None else None
    obj = link.object if link is not None else None
    try:
        return ap.register(subsystem, user=user, kind=kind, channel=PropertyAppeal.Channel.CABINET, applicant=subject,
                           contract=contract, object=obj, summary=summary, author_user=user,
                           applicant_contact=user.email or "")
    except ap.AppealError as exc:
        raise TenantError(str(exc)) from exc


def appeals_qs(subsystem, subjects):
    return PropertyAppeal.objects.filter(subsystem=subsystem, applicant__in=subjects).select_related("contract")

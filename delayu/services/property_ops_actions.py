"""Действия по задачам очереди: доводят задачу до договора, торгов, карточки или претензии."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyObject
from delayu.models_property_contracts import LeaseContract, PaymentSchedule
from delayu.models_property_integrations import PropertyExchange
from delayu.models_property_ops import PropertyOpsQueue
from delayu.models_property_trades import Auction
from delayu.services import property_contracts as contracts
from delayu.services import property_ops as ops
from delayu.services.property_debt import contract_balance

QK = PropertyOpsQueue.Kind


class OpsActionError(ops.PropertyOpsError):
    pass


def _item(item: PropertyOpsQueue) -> PropertyOpsQueue:
    if item.status not in (PropertyOpsQueue.Status.OPEN, PropertyOpsQueue.Status.IN_PROGRESS):
        raise OpsActionError("Задача уже закрыта")
    return item


def _start_price(obj: PropertyObject) -> Decimal:
    item = obj.contract_items.select_related("contract").order_by("-contract__date_from").first()
    if item is None:
        return Decimal(10000)
    obligation = item.contract.obligations.order_by("pk").first()
    terms = obligation.terms.order_by("-valid_from").first() if obligation else None
    raw = (terms.params or {}).get("annual_amount") if terms else None
    try:
        amount = Decimal(str(raw))
    except (ArithmeticError, ValueError, TypeError):
        amount = Decimal(0)
    return amount if amount > 0 else Decimal(10000)


@transaction.atomic
def convert_to_actual_use(item: PropertyOpsQueue, *, user) -> LeaseContract:
    """Оформляет фактическое пользование по договору из задачи и закрывает задачу."""
    item = _item(item)
    source = item.contract
    if source is None:
        raise OpsActionError("В задаче нет договора")
    day = timezone.localdate()
    existing = LeaseContract.objects.filter(
        subsystem=source.subsystem, tenant=source.tenant, kind=LeaseContract.Kind.ACTUAL_USE,
        status=LeaseContract.Status.ACTIVE,
    ).first()
    if existing:
        ops.resolve(item, user=user, resolution=f"Уже действует {existing.number}")
        return existing
    rows = list(source.items.select_related("object"))
    if not rows:
        raise OpsActionError("В договоре нет объектов")
    previous = source.obligations.order_by("pk").first()
    params = {}
    if previous:
        terms = previous.terms.order_by("-valid_from").first()
        params = dict(terms.params or {}) if terms else {}
    obligation = None
    if previous:
        obligation = {
            "method": previous.method,
            "periodicity": previous.periodicity,
            "due_rule": previous.due_rule,
            "due_day": previous.due_day,
            "kbk": previous.kbk,
            "oktmo": previous.oktmo,
            "penalty_rule": previous.penalty_rule,
            "date_from": day,
        }
    contract = contracts.create_contract(
        source.subsystem,
        fields={
            "kind": LeaseContract.Kind.ACTUAL_USE,
            "signed_at": day,
            "lessor": source.lessor,
            "tenant": source.tenant,
            "date_from": day,
            "basis": LeaseContract.Basis.OTHER,
            "notes": f"Оформлено из очереди по договору {source.number}",
        },
        items=[{"object": row.object, "area": row.area, "purpose": row.purpose} for row in rows],
        obligation=obligation,
        params=params,
        user=user,
    )
    contracts.activate(contract)
    ops.resolve(item, user=user, resolution=f"Оформлен договор {contract.number}")
    item.url = reverse("property-contract-detail", args=[contract.pk])
    item.save(update_fields=["url"])
    return contract


@transaction.atomic
def send_to_auction(item: PropertyOpsQueue, *, user) -> Auction:
    """Ставит свободный объект казны лотом на аукцион права аренды."""
    from delayu.services import property_trades as trades

    item = _item(item)
    obj = item.object
    if obj is None:
        raise OpsActionError("В задаче нет объекта")
    land = obj.kind == PropertyObject.Kind.LAND
    purpose = Auction.Purpose.LAND_LEASE if land else Auction.Purpose.LEASE
    try:
        auction = trades.create_auction(
            item.subsystem, user=user, purpose=purpose, form=Auction.Form.AUCTION,
            title=f"Право аренды: {obj.name or obj.reg_number}",
            notes="Сформировано из очереди свободного фонда",
        )
        trades.add_lot(auction, obj=obj, start_price=_start_price(obj), lease_years=5)
    except trades.TradeError as exc:
        raise OpsActionError(str(exc)) from exc
    ops.resolve(item, user=user, resolution=f"Торги {auction.number}")
    item.url = reverse("property-auction-detail", args=[auction.pk])
    item.save(update_fields=["url"])
    return auction


@transaction.atomic
def apply_egrn(item: PropertyOpsQueue, *, user) -> list[str]:
    """Вносит в карточку все применимые расхождения последней выписки."""
    from delayu.services.property_egrn import EgrnError, apply_extract

    item = _item(item)
    exchange = item.exchange
    if exchange is None or exchange.status != PropertyExchange.Status.ANSWERED:
        raise OpsActionError("Нет полученной выписки — закройте задачу или дождитесь ответа")
    codes = [str(i) for i, row in enumerate(exchange.diff or []) if row.get("applicable")]
    if not codes:
        raise OpsActionError("В выписке нет сведений, которые можно внести автоматически")
    try:
        applied = apply_extract(exchange, codes, user=user)
    except EgrnError as exc:
        raise OpsActionError(str(exc)) from exc
    ops.resolve(item, user=user, resolution="Внесены сведения выписки: " + ", ".join(applied)[:400])
    return applied


@transaction.atomic
def claim_from_contract(item: PropertyOpsQueue, *, user):
    """Претензия по договору задачи, если есть долг и нет запрета наблюдения."""
    from delayu.services.property_claims import ClaimError, create_claim

    item = _item(item)
    contract = item.contract
    if contract is None:
        raise OpsActionError("В задаче нет договора")
    day = timezone.localdate()
    try:
        claim = create_claim(contract, on_date=day, user=user, note="Сформирована из очереди работ")
    except ClaimError as exc:
        raise OpsActionError(str(exc)) from exc
    ops.resolve(item, user=user, resolution=f"Претензия {claim.number}")
    item.url = reverse("property-claim-detail", args=[claim.pk])
    item.save(update_fields=["url"])
    return claim


def scan_installment_breach(subsystem, today: date | None = None) -> int:
    """Просроченный взнос по графику 159-ФЗ при ненулевом долге."""
    today = today or timezone.localdate()
    count = 0
    contracts = LeaseContract.objects.filter(
        subsystem=subsystem, kind=LeaseContract.Kind.SALE_INSTALLMENT, status=LeaseContract.Status.ACTIVE,
    ).select_related("tenant")
    for contract in contracts:
        late = PaymentSchedule.objects.filter(obligation__contract=contract, due_date__lt=today).order_by("due_date").first()
        if late is None:
            continue
        if contract_balance(contract, today)["debt"] <= 0:
            continue
        ops.upsert_item(
            subsystem, QK.CONTRACT_GAP, f"inst:{contract.pk}",
            title=f"Рассрочка 159-ФЗ: просрочен взнос по {contract.number}",
            body=f"Срок взноса {late.due_date:%d.%m.%Y}, контрагент {contract.tenant}",
            url=reverse("property-contract-detail", args=[contract.pk]),
            contract=contract,
            due_date=late.due_date,
            priority=PropertyOpsQueue.Priority.HIGH,
            payload={"schedule_id": late.pk},
        )
        count += 1
    return count


ACTIONS = {
    "actual_use": convert_to_actual_use,
    "to_trade": send_to_auction,
    "apply_egrn": apply_egrn,
    "claim": claim_from_contract,
}

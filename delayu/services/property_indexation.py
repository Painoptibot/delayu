"""Массовая индексация параметра договоров с предпросмотром, перерасчётом и откатом."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from delayu.models_property_contracts import (
    FinancialObligation,
    IndexationRun,
    LeaseContract,
    ObligationTerms,
)
from delayu.services import property_formula
from delayu.services.property_accrual import (
    AccrualError,
    annual_amount,
    money,
    recalc,
    terms_on,
)


class IndexationError(ValueError):
    pass


def candidates(subsystem, *, param_code: str, effective_from: date, filters: dict):
    qs = FinancialObligation.objects.filter(
        contract__subsystem=subsystem, contract__status=LeaseContract.Status.ACTIVE, schedule__isnull=True,
        date_from__lt=effective_from,
    ).select_related("contract", "contract__tenant", "method").distinct()
    if filters.get("contract_kind"):
        qs = qs.filter(contract__kind=filters["contract_kind"])
    if filters.get("method_id"):
        qs = qs.filter(method_id=filters["method_id"])
    for ob in qs:
        end = ob.date_to or ob.contract.end_date()
        if end and end < effective_from:
            continue
        try:
            params = terms_on(ob, effective_from)
        except AccrualError:
            continue
        if param_code in params and params[param_code] not in (None, ""):
            yield ob, params


def preview(subsystem, *, param_code: str, coefficient: Decimal, effective_from: date, filters: dict) -> list[dict]:
    rows = []
    for ob, params in candidates(subsystem, param_code=param_code, effective_from=effective_from, filters=filters):
        old = Decimal(str(params[param_code]))
        new = money(old * coefficient)
        conflict = ob.terms.filter(valid_from=effective_from).exists()
        try:
            old_annual, _ = annual_amount(ob, effective_from)
            new_annual = property_formula.evaluate(
                ob.method.formula if ob.method_id else "annual_amount",
                {**_ref_values(ob, effective_from), **params, param_code: new},
            )
        except (AccrualError, property_formula.FormulaError) as exc:
            rows.append({"obligation": ob, "old": old, "new": new, "error": str(exc), "conflict": conflict})
            continue
        rows.append({
            "obligation": ob, "old": old, "new": new, "old_annual": money(old_annual), "new_annual": money(new_annual),
            "conflict": conflict, "error": "",
        })
    return rows


def _ref_values(ob, day):
    from delayu.services.property_accrual import reference_values

    formula = ob.method.formula if ob.method_id else "annual_amount"
    return reference_values(ob.contract.subsystem, property_formula.names(formula), day)


@transaction.atomic
def apply(subsystem, *, param_code: str, coefficient: Decimal, effective_from: date, filters: dict, user=None,
          note: str = "") -> IndexationRun:
    if coefficient <= 0:
        raise IndexationError("Коэффициент должен быть больше нуля")
    run = IndexationRun.objects.create(
        subsystem=subsystem, effective_from=effective_from, param_code=param_code, coefficient=coefficient,
        filters=filters, note=note, author=user,
    )
    items = []
    for row in preview(subsystem, param_code=param_code, coefficient=coefficient, effective_from=effective_from, filters=filters):
        ob = row["obligation"]
        if row["error"] or row["conflict"]:
            items.append({"obligation_id": ob.pk, "contract": str(ob.contract), "skipped": row["error"] or "Есть редакция на эту дату"})
            continue
        params = {**terms_on(ob, effective_from), param_code: str(row["new"])}
        ObligationTerms.objects.create(
            obligation=ob, valid_from=effective_from, params=params, indexation=run, author=user,
            note=f"Индексация ×{coefficient}" + (f": {note}" if note else ""),
        )
        ob._terms_cache = None
        adjustments = recalc(ob, effective_from, reason=f"Индексация с {effective_from:%d.%m.%Y}", user=user)
        items.append({
            "obligation_id": ob.pk, "contract": str(ob.contract), "old": str(row["old"]), "new": str(row["new"]),
            "old_annual": str(row["old_annual"]), "new_annual": str(row["new_annual"]),
            "adjustments": [a.pk for a in adjustments],
        })
    run.items = items
    run.save(update_fields=["items"])
    return run


@transaction.atomic
def rollback(run: IndexationRun, user=None) -> int:
    run = IndexationRun.objects.select_for_update().get(pk=run.pk)
    if run.status != IndexationRun.Status.APPLIED:
        raise IndexationError("Индексация уже отменена")
    obligations = list(FinancialObligation.objects.filter(terms__indexation=run).distinct())
    ObligationTerms.objects.filter(indexation=run).delete()
    for ob in obligations:
        recalc(ob, run.effective_from, reason=f"Отмена индексации с {run.effective_from:%d.%m.%Y}", user=user)
    run.status = IndexationRun.Status.ROLLED_BACK
    run.rolled_back_at = timezone.now()
    run.save(update_fields=["status", "rolled_back_at"])
    return len(obligations)

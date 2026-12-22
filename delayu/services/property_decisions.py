"""Решения по имуществу (P13): подготовка, согласование, подписание и исполнение в реестре."""

from __future__ import annotations

import io
from datetime import date

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from delayu.models_property import (
    PropertyBasisDocument,
    PropertyDisposal,
    PropertyEncumbrance,
    PropertyLegalState,
    PropertyObject,
    PropertyRight,
)
from delayu.models_property_casework import PropertyDecision, PropertyDecisionItem
from delayu.services import property_casework as cw
from delayu.services.property_history import HistoryError
from delayu.services.property_objects import change_object, exclude_object

D = PropertyDecision
K = D.Kind
S = D.Status

HOLDER_RIGHTS = (PropertyRight.Kind.OPERATIVE, PropertyRight.Kind.ECONOMIC, PropertyRight.Kind.PERMANENT_USE)
ASSIGN_RIGHT = {
    K.ASSIGN_OPERATIVE: PropertyRight.Kind.OPERATIVE,
    K.ASSIGN_ECONOMIC: PropertyRight.Kind.ECONOMIC,
    K.LAND_PERMANENT: PropertyRight.Kind.PERMANENT_USE,
}
ENCUMBRANCE = {K.FREE_USE: PropertyEncumbrance.Kind.FREE_USE, K.LAND_SERVITUDE: PropertyEncumbrance.Kind.SERVITUDE}
DISPOSAL = {K.WRITE_OFF: PropertyDisposal.Kind.WRITE_OFF, K.TRANSFER: PropertyDisposal.Kind.TRANSFER}
NEEDS_RECIPIENT = {*ASSIGN_RIGHT, *ENCUMBRANCE}
NEEDS_OBJECT = {*ASSIGN_RIGHT, *ENCUMBRANCE, *DISPOSAL, K.WITHDRAW, K.SMP_INCLUDE, K.SMP_EXCLUDE, K.LAND_PERMITTED_USE}
LAND_ONLY = {K.LAND_PERMANENT, K.LAND_SERVITUDE, K.LAND_PERMITTED_USE}
ACT_TO_BASIS = {
    D.ActKind.ORDER: PropertyBasisDocument.Kind.ORDER,
    D.ActKind.RESOLUTION: PropertyBasisDocument.Kind.RESOLUTION,
    D.ActKind.DECREE: PropertyBasisDocument.Kind.ORDER,
}
EFFECT = {
    K.ASSIGN_OPERATIVE: "Право оперативного управления получателя, прежние права закрываются, объект выходит из казны",
    K.ASSIGN_ECONOMIC: "Право хозяйственного ведения получателя, прежние права закрываются, объект выходит из казны",
    K.WITHDRAW: "Права правообладателя прекращаются, объект включается в казну",
    K.WRITE_OFF: "Объект исключается из реестра (списание)",
    K.TRANSFER: "Объект исключается из реестра (передача в иную собственность)",
    K.FREE_USE: "Обременение «безвозмездное пользование» в пользу получателя",
    K.SMP_INCLUDE: "Правовое состояние «перечень МСП» с даты исполнения",
    K.SMP_EXCLUDE: "Правовое состояние «перечень МСП» прекращается",
    K.LAND_PERMANENT: "Право постоянного (бессрочного) пользования получателя",
    K.LAND_SERVITUDE: "Обременение «сервитут» в пользу получателя",
    K.LAND_PERMITTED_USE: "Новый вид разрешённого использования в карточке ЗУ",
}


class DecisionError(cw.CaseError):
    pass


@transaction.atomic
def create(subsystem, *, user=None, **fields) -> D:
    today = timezone.localdate()
    decision = D.objects.create(subsystem=subsystem, number=cw.next_number(subsystem, "decision", "Р", today.year),
                                created_by=user, **fields)
    cw.log(decision, "Проект решения зарегистрирован", user=user)
    return decision


def add_item(decision: D, *, obj: PropertyObject | None = None, **fields) -> PropertyDecisionItem:
    if decision.status not in (S.DRAFT, S.APPROVAL):
        raise DecisionError("Состав меняется только в проекте решения")
    if obj is not None:
        if obj.subsystem_id != decision.subsystem_id:
            raise DecisionError("Объект другой подсистемы")
        if obj.status == PropertyObject.Status.EXCLUDED:
            raise DecisionError(f"Объект {obj.reg_number} исключён из реестра")
        if decision.kind in LAND_ONLY and obj.kind != PropertyObject.Kind.LAND:
            raise DecisionError("Для этого вида решения нужен земельный участок")
        if decision.items.filter(object=obj).exists():
            raise DecisionError(f"Объект {obj.reg_number} уже включён в решение")
    elif decision.kind in NEEDS_OBJECT:
        raise DecisionError("Выберите объект реестра")
    elif not (fields.get("description") or fields.get("cadastral_number")):
        raise DecisionError("Укажите объект реестра или описание земельного участка")
    if decision.kind == K.LAND_PERMITTED_USE and not fields.get("new_value"):
        raise DecisionError("Укажите новый вид разрешённого использования")
    return PropertyDecisionItem.objects.create(decision=decision, object=obj, **fields)


def remove_item(item: PropertyDecisionItem) -> None:
    if item.decision.status not in (S.DRAFT, S.APPROVAL):
        raise DecisionError("Состав меняется только в проекте решения")
    item.delete()


def _check_ready(decision: D) -> None:
    if decision.kind in NEEDS_RECIPIENT and not decision.recipient_id:
        raise DecisionError("Укажите правообладателя (получателя)")
    if not decision.items.exists():
        raise DecisionError("В решении нет ни одного объекта")


@transaction.atomic
def submit(decision: D, *, user=None, note: str = "") -> D:
    if decision.status != S.DRAFT:
        raise DecisionError("На согласование направляется только проект")
    _check_ready(decision)
    decision.status = S.APPROVAL
    decision.save(update_fields=["status", "updated_at"])
    cw.log(decision, "Направлено на согласование", user=user, note=note)
    return decision


@transaction.atomic
def return_to_draft(decision: D, *, user=None, note: str = "") -> D:
    if decision.status != S.APPROVAL:
        raise DecisionError("Вернуть на доработку можно только решение на согласовании")
    decision.status = S.DRAFT
    decision.save(update_fields=["status", "updated_at"])
    cw.log(decision, "Возвращено на доработку", user=user, note=note)
    return decision


@transaction.atomic
def sign(decision: D, *, act_number: str, act_date: date, user=None) -> D:
    if decision.status != S.APPROVAL:
        raise DecisionError("Подписывается решение, прошедшее согласование")
    if not act_number:
        raise DecisionError("Укажите номер акта")
    if act_date > timezone.localdate():
        raise DecisionError("Дата акта не может быть в будущем")
    _check_ready(decision)
    decision.basis = PropertyBasisDocument.objects.create(
        subsystem=decision.subsystem, kind=ACT_TO_BASIS[decision.act_kind], number=act_number, date=act_date,
        issuer=decision.issuer, title=decision.title,
    )
    decision.act_number, decision.act_date, decision.status = act_number, act_date, S.SIGNED
    decision.save(update_fields=["basis", "act_number", "act_date", "status", "updated_at"])
    cw.log(decision, f"Подписано: {decision.get_act_kind_display().lower()} № {act_number} от {act_date:%d.%m.%Y}",
           user=user, day=act_date)
    return decision


def _close_rights(obj: PropertyObject, day: date, basis) -> int:
    return obj.rights.filter(kind__in=HOLDER_RIGHTS, date_to__isnull=True, date_from__lt=day).update(
        date_to=day, termination_basis=basis
    )


def _execute_item(decision: D, item: PropertyDecisionItem, day: date, user) -> str:
    obj, basis, kind = item.object, decision.basis, decision.kind
    note = f"{decision.get_act_kind_display()} № {decision.act_number} от {decision.act_date:%d.%m.%Y}"
    if kind in ASSIGN_RIGHT:
        closed = _close_rights(obj, day, basis)
        PropertyRight.objects.create(object=obj, kind=ASSIGN_RIGHT[kind], holder=decision.recipient, date_from=day, basis=basis)
        change_object(obj, fields={"holder": decision.recipient, "in_treasury": False}, attrs={}, effective=day,
                      basis=basis, author=user, note=note)
        return f"Право: {PropertyRight.Kind(ASSIGN_RIGHT[kind]).label.lower()}; закрыто прежних прав: {closed}"
    if kind == K.WITHDRAW:
        closed = _close_rights(obj, day, basis)
        change_object(obj, fields={"holder": None, "in_treasury": True}, attrs={}, effective=day, basis=basis,
                      author=user, note=note)
        return f"Включён в казну; закрыто прав: {closed}"
    if kind in DISPOSAL:
        exclude_object(obj, kind=DISPOSAL[kind], day=day, basis=basis, author=user, note=note)
        return "Исключён из реестра"
    if kind in ENCUMBRANCE:
        PropertyEncumbrance.objects.create(object=obj, kind=ENCUMBRANCE[kind], beneficiary=decision.recipient,
                                           date_from=day, basis=basis, area=item.area)
        return f"Обременение: {PropertyEncumbrance.Kind(ENCUMBRANCE[kind]).label.lower()}"
    if kind == K.SMP_INCLUDE:
        if obj.legal_states.filter(kind=PropertyLegalState.Kind.SMP_LIST, date_to__isnull=True).exists():
            return "Уже в перечне МСП"
        PropertyLegalState.objects.create(object=obj, kind=PropertyLegalState.Kind.SMP_LIST, date_from=day, basis=basis)
        return "Включён в перечень МСП"
    if kind == K.SMP_EXCLUDE:
        n = obj.legal_states.filter(kind=PropertyLegalState.Kind.SMP_LIST, date_to__isnull=True, date_from__lt=day).update(
            date_to=day, termination_basis=basis
        )
        return "Исключён из перечня МСП" if n else "В перечне МСП не состоял"
    if kind == K.LAND_PERMITTED_USE:
        change_object(obj, fields={"purpose": item.new_value}, attrs={}, effective=day, basis=basis, author=user, note=note)
        return f"ВРИ: {item.new_value}"
    return "Учтено"


@transaction.atomic
def execute(decision: D, *, day: date, user=None) -> D:
    """Исполнение подписанного решения: изменения реестра по каждому пункту; при ошибке не меняется ничего."""
    if decision.status != S.SIGNED:
        raise DecisionError("Исполняется только подписанное решение")
    if day < decision.act_date:
        raise DecisionError(f"Дата исполнения раньше даты акта ({decision.act_date:%d.%m.%Y})")
    if day > timezone.localdate():
        raise DecisionError("Дата исполнения не может быть в будущем")
    from delayu.services.property_ops_registry import precheck_decision

    block_codes = {"excluded", "subsystem", "land"}
    conflicts = precheck_decision(decision)
    hard = [c for c in conflicts if c.get("code") in block_codes]
    if hard:
        raise DecisionError(hard[0]["message"])
    for item in decision.items.select_related("object").filter(executed=False):
        label = item.object.reg_number if item.object else (item.cadastral_number or item.description)
        if item.object and item.object.status == PropertyObject.Status.EXCLUDED:
            raise DecisionError(f"{label}: объект уже исключён из реестра")
        try:
            item.result = _execute_item(decision, item, day, user)
        except HistoryError as exc:
            raise DecisionError(f"{label}: {exc}") from exc
        item.executed = True
        item.save(update_fields=["executed", "result"])
    decision.status, decision.effective_date = S.EXECUTED, day
    decision.save(update_fields=["status", "effective_date", "updated_at"])
    cw.log(decision, "Исполнено в реестре", user=user, day=day,
           note=f"Пунктов: {decision.items.count()}. {EFFECT.get(decision.kind, '')}".strip())
    return decision


@transaction.atomic
def cancel(decision: D, *, user=None, note: str = "") -> D:
    if decision.status in (S.EXECUTED, S.CANCELLED):
        raise DecisionError("Исполненное или отменённое решение не отменяется")
    if not note:
        raise DecisionError("Укажите причину отмены")
    decision.status = S.CANCELLED
    decision.save(update_fields=["status", "updated_at"])
    cw.log(decision, "Отменено", user=user, note=note)
    return decision


def document_context(decision: D) -> dict:
    recipient = decision.recipient
    return {
        "decision": {
            "number": decision.number, "kind": decision.get_kind_display(), "title": decision.title,
            "act_kind": decision.get_act_kind_display().upper(), "act_number": decision.act_number or "____",
            "act_date": decision.act_date, "notes": decision.notes, "issuer": decision.issuer,
            "act_date_text": f"{decision.act_date:%d.%m.%Y}" if decision.act_date else "____________",
        },
        "recipient": {
            "name": recipient.name if recipient else "", "inn": recipient.inn if recipient else "",
            "text": (f"{recipient.name} (ИНН {recipient.inn})" if recipient.inn else recipient.name) if recipient else "",
        },
        "applicant": str(decision.applicant or ""),
        "items": [
            {
                "n": i, "reg_number": it.object.reg_number if it.object else "",
                "name": it.object.name if it.object else it.description,
                "address": it.object.address if it.object else "",
                "cadastral_number": (it.object.cadastral_number if it.object else "") or it.cadastral_number,
                "area": it.area or (it.object.area if it.object else None) or "",
                "new_value": it.new_value,
            }
            for i, it in enumerate(decision.items.select_related("object"), start=1)
        ],
        "today": timezone.localdate(),
    }


def generate(decision: D, user=None):
    return cw.make_document(decision, "decision_act", document_context(decision),
                            title=f"Проект решения {decision.number}", user=user,
                            file_name=f"decision_{decision.pk}.docx")


def summary(subsystem) -> dict:
    qs = D.objects.filter(subsystem=subsystem)
    by_status = dict(qs.values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
    today = timezone.localdate()
    return {
        "statuses": [{"code": c, "label": label, "count": by_status.get(c, 0)} for c, label in S.choices],
        "overdue": qs.filter(status__in=(S.DRAFT, S.APPROVAL), due_date__lt=today).count(),
        "to_execute": by_status.get(S.SIGNED, 0),
    }


def decisions_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Решения"
    ws.append(["Номер", "Вид решения", "Заголовок", "Статус", "Получатель", "Акт", "Дата акта", "Исполнено", "Объектов"])
    for d in queryset.select_related("recipient").annotate(n=Count("items")):
        ws.append([d.number, d.get_kind_display(), d.title, d.get_status_display(), str(d.recipient or ""),
                   f"{d.get_act_kind_display()} № {d.act_number}" if d.act_number else "", d.act_date, d.effective_date, d.n])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

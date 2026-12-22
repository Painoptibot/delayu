"""P16. Обращения и муниципальные услуги: регистрация, сроки, приостановление, ответ, выписка, статусы ЕПГУ.

Сроки: обращения граждан — 30 дней (59-ФЗ), выписка — 10 дней, предоставление ЗУ — 20 дней (ст. 39.17 ЗК РФ),
схема — 14 дней, извещение 101-ФЗ — 30 дней на решение о покупке. Сроки уточняются административными регламентами.
До подключения к ЕПГУ статусы уходят в эмулятор и пишутся в журнал обращения.
"""

from __future__ import annotations

import io
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from delayu.models_property_casework import PropertyDecision
from delayu.models_property_requests import PropertyAppeal
from delayu.services import property_casework as cw

Ap = PropertyAppeal
K = Ap.Kind
S = Ap.Status
DAYS = {K.EXTRACT: 10, K.RIGHTS_INFO: 30, K.LAND: 20, K.SCHEME: 14, K.PRELIMINARY: 20, K.LEASE: 30, K.BUYOUT: 30,
        K.AGRI_NOTICE: 30, K.TENANT: 30, K.COMPLAINT: 30, K.OTHER: 30}
DECISION_KIND = {K.SCHEME: PropertyDecision.Kind.LAND_SCHEME, K.PRELIMINARY: PropertyDecision.Kind.LAND_PRELIMINARY,
                 K.LAND: PropertyDecision.Kind.OTHER, K.LEASE: PropertyDecision.Kind.OTHER}
EPGU_STATUS = {
    S.REGISTERED: "Заявление зарегистрировано",
    S.IN_WORK: "Заявление принято к рассмотрению",
    S.SUSPENDED: "Предоставление услуги приостановлено",
    S.ANSWERED: "Услуга оказана",
    S.REFUSED: "Отказано в предоставлении услуги",
    S.WITHDRAWN: "Заявление отозвано",
}
OPEN = (S.REGISTERED, S.IN_WORK, S.SUSPENDED)
SUSPEND_MAX_DAYS = 30


class AppealError(cw.CaseError):
    pass


def _push_epgu(appeal: Ap, user=None, day: date | None = None) -> None:
    if appeal.channel != Ap.Channel.EPGU:
        return
    appeal.epgu_status = EPGU_STATUS[appeal.status]
    appeal.save(update_fields=["epgu_status"])
    cw.log(appeal, f"Статус передан на ЕПГУ: {appeal.epgu_status}", user=user, day=day, note="Эмулятор ЕПГУ (СМЭВ 3)")


@transaction.atomic
def register(subsystem, *, user=None, **fields) -> Ap:
    received = fields.setdefault("received_at", timezone.localdate())
    if not (fields.get("applicant") or fields.get("applicant_name")):
        raise AppealError("Укажите заявителя")
    if not fields.get("summary"):
        raise AppealError("Укажите содержание обращения")
    fields.setdefault("deadline", received + timedelta(days=DAYS[fields["kind"]]))
    obj = fields.get("object")
    if obj and not fields.get("cadastral_number"):
        fields["cadastral_number"] = obj.cadastral_number
    appeal = Ap.objects.create(subsystem=subsystem, number=cw.next_number(subsystem, "appeal", "О", received.year, 5), **fields)
    cw.log(appeal, f"Зарегистрировано ({appeal.get_channel_display()})", user=user, day=received)
    _push_epgu(appeal, user, received)
    return appeal


def epgu_inbox(subsystem, *, kind: str, applicant_name: str, summary: str, user=None, **fields) -> Ap:
    """Приём заявления с ЕПГУ: номер заявления портала, канал ЕПГУ, сразу статус «зарегистрировано» обратно."""
    today = timezone.localdate()
    count = Ap.objects.filter(subsystem=subsystem, channel=Ap.Channel.EPGU).count() + 1
    return register(subsystem, user=user, kind=kind, channel=Ap.Channel.EPGU, applicant_name=applicant_name,
                    summary=summary, epgu_number=f"{today:%Y%m%d}{subsystem.pk:03d}{count:05d}", received_at=today, **fields)


@transaction.atomic
def take(appeal: Ap, *, user=None, assignee=None) -> Ap:
    if appeal.status != S.REGISTERED:
        raise AppealError("Принять в работу можно зарегистрированное обращение")
    appeal.status, appeal.assignee = S.IN_WORK, assignee or appeal.assignee or user
    appeal.save(update_fields=["status", "assignee"])
    cw.log(appeal, f"Принято в работу: {appeal.assignee}", user=user)
    _push_epgu(appeal, user)
    return appeal


@transaction.atomic
def suspend(appeal: Ap, *, until: date, reason: str, user=None) -> Ap:
    if appeal.status not in (S.REGISTERED, S.IN_WORK):
        raise AppealError("Приостановить можно обращение в работе")
    today = timezone.localdate()
    if not reason:
        raise AppealError("Укажите основание приостановления")
    if until <= today or (until - today).days > SUSPEND_MAX_DAYS:
        raise AppealError(f"Срок приостановления — до {SUSPEND_MAX_DAYS} дней")
    appeal.status, appeal.suspended_until = S.SUSPENDED, until
    appeal.deadline = appeal.deadline + timedelta(days=(until - today).days)
    appeal.save(update_fields=["status", "suspended_until", "deadline"])
    cw.log(appeal, f"Приостановлено до {until:%d.%m.%Y}", user=user, note=reason)
    _push_epgu(appeal, user)
    return appeal


@transaction.atomic
def resume(appeal: Ap, *, user=None) -> Ap:
    if appeal.status != S.SUSPENDED:
        raise AppealError("Обращение не приостановлено")
    appeal.status = S.IN_WORK
    appeal.save(update_fields=["status"])
    cw.log(appeal, "Рассмотрение возобновлено", user=user)
    _push_epgu(appeal, user)
    return appeal


@transaction.atomic
def answer(appeal: Ap, *, text: str, day: date, refuse: bool = False, user=None, with_extract: bool = False) -> Ap:
    if appeal.status not in OPEN:
        raise AppealError("Ответ уже дан")
    if not text:
        raise AppealError("Укажите текст ответа")
    if day < appeal.received_at:
        raise AppealError("Дата ответа раньше поступления")
    if with_extract:
        if refuse:
            raise AppealError("При отказе выписка не выдаётся")
        if not appeal.object_id:
            raise AppealError("Для выписки укажите объект реестра")
        from delayu.services.property_extract import ExtractError, issue_extract

        try:
            appeal.extract = issue_extract(appeal.subsystem, [appeal.object], day=day, user=user,
                                           recipient=appeal.applicant_display, purpose=f"Обращение {appeal.number}")
        except ExtractError as exc:
            raise AppealError(str(exc)) from exc
    appeal.answer, appeal.answered_at = text, day
    appeal.status = S.REFUSED if refuse else S.ANSWERED
    appeal.save()
    appeal.answer_document = cw.make_document(appeal, "appeal_answer", document_context(appeal), user=user,
                                              title=f"Ответ на обращение {appeal.number}", file_name=f"otvet_{appeal.pk}.docx")
    appeal.save(update_fields=["answer_document"])
    late = day > appeal.deadline
    cw.log(appeal, ("Отказ" if refuse else "Ответ дан") + (" с нарушением срока" if late else ""), user=user, day=day)
    _push_epgu(appeal, user, day)
    return appeal


@transaction.atomic
def withdraw(appeal: Ap, *, user=None, note: str = "") -> Ap:
    if appeal.status not in OPEN:
        raise AppealError("Рассмотрение уже завершено")
    appeal.status = S.WITHDRAWN
    appeal.save(update_fields=["status"])
    cw.log(appeal, "Отозвано заявителем", user=user, note=note)
    _push_epgu(appeal, user)
    return appeal


@transaction.atomic
def to_decision(appeal: Ap, *, user=None) -> PropertyDecision:
    """Проект решения по заявлению на земельную или имущественную услугу."""
    from delayu.services import property_decisions as dec

    if appeal.kind not in DECISION_KIND:
        raise AppealError("По этому виду обращения решение не готовится")
    if appeal.decision_id:
        raise AppealError("Проект решения уже создан")
    if appeal.status not in OPEN:
        raise AppealError("Рассмотрение завершено")
    decision = dec.create(appeal.subsystem, user=user, kind=DECISION_KIND[appeal.kind], applicant=appeal.applicant,
                          application_date=appeal.received_at, due_date=appeal.deadline,
                          title=f"По заявлению {appeal.applicant_display} ({appeal.get_kind_display().lower()})",
                          notes=f"заявление № {appeal.number} от {appeal.received_at:%d.%m.%Y}")
    try:
        if appeal.object_id:
            dec.add_item(decision, obj=appeal.object)
        else:
            dec.add_item(decision, cadastral_number=appeal.cadastral_number, description=appeal.summary[:512])
    except dec.DecisionError as exc:
        raise AppealError(str(exc)) from exc
    appeal.decision = decision
    if appeal.status == S.REGISTERED:
        appeal.status = S.IN_WORK
    appeal.save(update_fields=["decision", "status"])
    cw.log(appeal, f"Подготовлен проект решения {decision.number}", user=user)
    return decision


def document_context(appeal: Ap) -> dict:
    applicant = appeal.applicant
    address = (applicant.postal_address or applicant.legal_address) if applicant else appeal.applicant_contact
    return {
        "appeal": {
            "number": appeal.number, "received_at": appeal.received_at, "kind": appeal.get_kind_display(),
            "summary": appeal.summary, "answer": appeal.answer or "", "answered_at": appeal.answered_at or timezone.localdate(),
            "epgu_number": appeal.epgu_number, "refused": appeal.status == S.REFUSED,
            "extract": appeal.extract.number if appeal.extract_id else "",
        },
        "applicant": {"name": appeal.applicant_display, "address": address or ""},
        "today": timezone.localdate(),
    }


def summary(subsystem) -> dict:
    qs = Ap.objects.filter(subsystem=subsystem)
    by_status = dict(qs.values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
    today = timezone.localdate()
    return {
        "statuses": [{"code": c, "label": label, "count": by_status.get(c, 0)} for c, label in S.choices],
        "overdue": qs.filter(status__in=OPEN, deadline__lt=today).count(),
        "due_soon": qs.filter(status__in=OPEN, deadline__gte=today, deadline__lte=today + timedelta(days=3)).count(),
        "epgu": qs.filter(channel=Ap.Channel.EPGU, status__in=OPEN).count(),
    }


def appeals_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Обращения"
    ws.append(["Номер", "Поступило", "Канал", "ЕПГУ", "Вид", "Заявитель", "Объект", "Содержание", "Срок", "Статус",
               "Ответ", "Исполнитель"])
    for a in queryset.select_related("applicant", "object", "assignee"):
        ws.append([a.number, a.received_at, a.get_channel_display(), a.epgu_number, a.get_kind_display(), a.applicant_display,
                   a.object.reg_number if a.object else a.cadastral_number, a.summary[:500], a.deadline, a.get_status_display(),
                   a.answered_at, str(a.assignee or "")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

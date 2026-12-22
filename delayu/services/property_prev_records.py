"""Выявление правообладателей ранее учтённых объектов (ст. 69.1 218-ФЗ в ред. 518-ФЗ)."""

from __future__ import annotations

import io
from datetime import date, timedelta

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from delayu.models import DocumentFile
from delayu.models_property import (
    PropertyCounter,
    PropertyPrevRecordCase,
    PropertyPrevRecordEvent,
)
from delayu.services import property_templates

Case = PropertyPrevRecordCase
Stage = Case.Stage
Result = Case.Result

OBJECTION_DAYS = 45
STAGE_ORDER = [Stage.IDENTIFIED, Stage.REQUESTS, Stage.DRAFT, Stage.DECISION, Stage.ROSREESTR, Stage.CLOSED]
CEASED_KINDS = {Case.ObjectKind.BUILDING, Case.ObjectKind.STRUCTURE, Case.ObjectKind.UNFINISHED}

DOCUMENTS = {
    "prev518_decision": {"label": "Проект решения", "stages": {Stage.REQUESTS, Stage.DRAFT, Stage.DECISION}, "needs_candidate": True},
    "prev518_notice": {"label": "Уведомление лицу", "stages": {Stage.DRAFT}, "needs_candidate": True},
    "prev518_rosreestr": {"label": "Письмо в Росреестр", "stages": {Stage.DECISION, Stage.ROSREESTR}, "needs_candidate": True},
    "prev518_inspection": {"label": "Акт осмотра", "stages": set(STAGE_ORDER), "needs_candidate": False},
}


class PrevRecordError(ValueError):
    pass


def next_case_number(subsystem, year: int) -> str:
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(
            subsystem=subsystem, key=f"prev518:{year}"
        )
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"518-{year}-{counter.value:05d}"


@transaction.atomic
def open_case(subsystem, *, user=None, **fields) -> Case:
    identified = fields.setdefault("identified_at", timezone.localdate())
    case = Case.objects.create(subsystem=subsystem, number=next_case_number(subsystem, identified.year), **fields)
    PropertyPrevRecordEvent.objects.create(case=case, stage=Stage.IDENTIFIED, date=identified, author=user, note="Дело открыто")
    return case


def next_stage(case: Case):
    if case.stage == Stage.CLOSED:
        return None
    return STAGE_ORDER[STAGE_ORDER.index(case.stage) + 1]


def objection_period_over(case: Case, today: date | None = None) -> bool:
    today = today or timezone.localdate()
    return bool(case.objection_deadline and today > case.objection_deadline)


@transaction.atomic
def advance(case: Case, *, day: date, user=None, note: str = "", decision_number: str = "") -> Case:
    """Переводит дело на следующий этап; закрытие — с результатом."""
    target = next_stage(case)
    if target is None:
        raise PrevRecordError("Дело уже закрыто")
    last_event = case.events.order_by("-date", "-pk").first()
    if last_event and day < last_event.date:
        raise PrevRecordError(f"Дата раньше предыдущего события ({last_event.date:%d.%m.%Y})")
    if target == Stage.REQUESTS:
        case.requests_sent_at = day
    elif target == Stage.DRAFT:
        if not case.candidate_id:
            raise PrevRecordError("Укажите предполагаемого правообладателя")
        case.notice_sent_at = day
        case.objection_deadline = day + timedelta(days=OBJECTION_DAYS)
    elif target == Stage.DECISION:
        if case.objection_deadline and day <= case.objection_deadline:
            raise PrevRecordError(
                f"Решение принимается после окончания срока возражений ({case.objection_deadline:%d.%m.%Y})"
            )
        if not decision_number:
            raise PrevRecordError("Укажите номер решения")
        case.decision_number = decision_number
        case.decision_date = day
    elif target == Stage.ROSREESTR:
        case.rosreestr_sent_at = day
    elif target == Stage.CLOSED:
        case.result = Result.HOLDER
        case.closed_at = day
    case.stage = target
    case.save()
    PropertyPrevRecordEvent.objects.create(case=case, stage=target, date=day, author=user, note=note)
    return case


@transaction.atomic
def close_case(case: Case, *, result: str, day: date, user=None, note: str = "") -> Case:
    """Досрочное закрытие: объект прекратил существование, возражения, правообладатель не установлен."""
    if case.stage == Stage.CLOSED:
        raise PrevRecordError("Дело уже закрыто")
    if result not in (Result.CEASED, Result.OBJECTION, Result.NOT_FOUND):
        raise PrevRecordError("Недопустимый результат досрочного закрытия")
    if result == Result.CEASED:
        if case.object_kind not in CEASED_KINDS:
            raise PrevRecordError("Прекращение существования оформляется только для зданий, сооружений и ОНС")
        if not case.inspection_act_date:
            raise PrevRecordError("Укажите дату акта осмотра")
    if result == Result.OBJECTION and case.stage != Stage.DRAFT:
        raise PrevRecordError("Возражения принимаются на этапе размещения проекта решения")
    case.stage = Stage.CLOSED
    case.result = result
    case.closed_at = day
    case.save()
    PropertyPrevRecordEvent.objects.create(
        case=case, stage=Stage.CLOSED, date=day, author=user, note=note or Result(result).label
    )
    return case


def case_context(case: Case) -> dict:
    candidate = case.candidate
    return {
        "case": {
            "number": case.number,
            "cadastral_number": case.cadastral_number,
            "object_kind_label": case.get_object_kind_display().lower(),
            "address": case.address,
            "area": case.area,
            "right_kind": case.right_kind or "собственности",
            "right_document": case.right_document or "—",
            "objection_deadline": case.objection_deadline,
            "decision_number": case.decision_number,
            "decision_date": case.decision_date,
            "inspection_act_date": case.inspection_act_date,
        },
        "candidate": {
            "name": candidate.name if candidate else "",
            "inn": candidate.inn if candidate else "",
            "address": (candidate.postal_address or candidate.legal_address) if candidate else "",
        },
        "today": timezone.localdate(),
    }


@transaction.atomic
def generate_document(case: Case, code: str, user) -> DocumentFile:
    spec = DOCUMENTS.get(code)
    if spec is None:
        raise PrevRecordError("Неизвестный документ")
    if spec["needs_candidate"] and not case.candidate_id:
        raise PrevRecordError("Укажите предполагаемого правообладателя")
    if code == "prev518_inspection" and not case.inspection_act_date:
        raise PrevRecordError("Укажите дату акта осмотра")
    content = property_templates.render(case.subsystem, code, case_context(case))
    document = DocumentFile(
        subsystem=case.subsystem, title=f"{spec['label']} — дело {case.number}",
        doc_type=DocumentFile.DocType.OUTGOING, uploaded_by=user,
    )
    document.file.save(f"{code}_{case.number}.docx", ContentFile(content), save=False)
    document.save()
    PropertyPrevRecordEvent.objects.create(
        case=case, stage=case.stage, date=timezone.localdate(), author=user,
        note=f"Сформирован документ: {spec['label']}", document=document,
    )
    return document


def summary(subsystem) -> dict:
    qs = Case.objects.filter(subsystem=subsystem)
    by_stage = dict(qs.values_list("stage").annotate(n=Count("pk")).values_list("stage", "n"))
    by_result = dict(qs.exclude(result="").values_list("result").annotate(n=Count("pk")).values_list("result", "n"))
    today = timezone.localdate()
    return {
        "total": qs.count(),
        "stages": [{"code": c, "label": label, "count": by_stage.get(c, 0)} for c, label in Stage.choices],
        "results": [{"code": c, "label": label, "count": by_result.get(c, 0)} for c, label in Result.choices if c],
        "awaiting_decision": qs.filter(stage=Stage.DRAFT, objection_deadline__lt=today).count(),
        "today": today,
    }


def summary_docx(subsystem) -> bytes:
    return property_templates.render(subsystem, "prev518_summary", summary(subsystem))


def cases_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Дела 518-ФЗ"
    ws.append([
        "Номер", "Кадастровый номер", "Вид объекта", "Адрес", "Правообладатель", "Этап", "Результат",
        "Выявлен", "Проект решения", "Срок возражений", "Решение", "В Росреестр", "Закрыто",
    ])
    for c in queryset.select_related("candidate"):
        ws.append([
            c.number, c.cadastral_number, c.get_object_kind_display(), c.address, str(c.candidate or ""),
            c.get_stage_display(), c.get_result_display() if c.result else "", c.identified_at, c.notice_sent_at,
            c.objection_deadline, f"{c.decision_number} {c.decision_date or ''}".strip(), c.rosreestr_sent_at, c.closed_at,
        ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

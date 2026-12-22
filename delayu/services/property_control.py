"""P15. Контроль использования имущества и муниципальный земельный контроль.

Контрольные мероприятия по 248-ФЗ регистрируются в ЕРКНМ (до подключения — эмулятор), по итогам — акт,
нарушения, предписания со сроком устранения, контроль исполнения, направление материалов (Росреестр, суд).
"""

from __future__ import annotations

import io
from datetime import date

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from delayu.models_property_control import ControlEvent, ControlViolation
from delayu.services import property_casework as cw

E, V = ControlEvent, ControlViolation
ERKNM_KINDS = {E.Kind.INSPECTION, E.Kind.DOCUMENTARY, E.Kind.ONSITE, E.Kind.RAID, E.Kind.VISIT, E.Kind.WARNING}
NO_ACT_KINDS = {E.Kind.WARNING}
# Срок проведения: документарная и выездная проверка — не более 10 рабочих дней (ст. 72, 73 248-ФЗ), календарно с запасом.
MAX_DAYS = {E.Kind.DOCUMENTARY: 14, E.Kind.ONSITE: 14, E.Kind.RAID: 14, E.Kind.VISIT: 1, E.Kind.INSPECTION: 1}


class ControlError(cw.CaseError):
    pass


def erknm_number(event: E) -> str:
    return f"23{event.date_from:%y}{event.subsystem_id:03d}{event.pk:07d}"


@transaction.atomic
def create_event(subsystem, *, user=None, **fields) -> E:
    if fields["date_to"] < fields["date_from"]:
        raise ControlError("Окончание раньше начала")
    limit = MAX_DAYS.get(fields["kind"])
    if limit and (fields["date_to"] - fields["date_from"]).days + 1 > limit:
        raise ControlError(f"Срок мероприятия — не более {limit} дн.")
    if fields["kind"] == E.Kind.USE_CHECK and fields.get("scope") == E.Scope.LAND:
        raise ControlError("Проверка использования имущества относится к контролю имущества")
    if not (fields.get("object") or fields.get("cadastral_number") or fields.get("address")):
        raise ControlError("Укажите объект реестра, кадастровый номер или адрес")
    obj = fields.get("object")
    if obj and not fields.get("cadastral_number"):
        fields["cadastral_number"] = obj.cadastral_number
    if obj and not fields.get("address"):
        fields["address"] = obj.address
    event = E.objects.create(subsystem=subsystem, number=cw.next_number(subsystem, "control", "К", fields["date_from"].year),
                             created_by=user, **fields)
    if event.kind in ERKNM_KINDS:
        event.erknm_number = erknm_number(event)
        event.save(update_fields=["erknm_number"])
        cw.log(event, f"Зарегистрировано в ЕРКНМ № {event.erknm_number}", user=user, note="Эмулятор ЕРКНМ")
    else:
        cw.log(event, "Мероприятие зарегистрировано", user=user)
    return event


@transaction.atomic
def start(event: E, *, day: date, user=None) -> E:
    if event.status != E.Status.PLANNED:
        raise ControlError("Начать можно только запланированное мероприятие")
    if event.kind in NO_ACT_KINDS:
        raise ControlError("Предостережение не проводится, а объявляется")
    event.status = E.Status.IN_PROGRESS
    event.save(update_fields=["status"])
    cw.log(event, "Мероприятие начато", user=user, day=day)
    return event


@transaction.atomic
def announce_warning(event: E, *, day: date, text: str, user=None) -> E:
    if event.kind != E.Kind.WARNING or event.status != E.Status.PLANNED:
        raise ControlError("Объявляется только подготовленное предостережение")
    if not text:
        raise ControlError("Укажите содержание предостережения")
    event.findings, event.act_date, event.status = text, day, E.Status.CLOSED
    event.save(update_fields=["findings", "act_date", "status"])
    cw.log(event, "Предостережение объявлено", user=user, day=day, note=text)
    return event


def add_violation(event: E, **fields) -> V:
    if event.status not in (E.Status.IN_PROGRESS, E.Status.ACT):
        raise ControlError("Нарушения фиксируются при проведении мероприятия")
    if not fields.get("description"):
        raise ControlError("Опишите нарушение")
    return V.objects.create(event=event, **fields)


PHOTO_MAX = 15 * 1024 * 1024
PHOTO_SIGNATURES = (b"\xff\xd8\xff", b"\x89PNG", b"\x00\x00\x00")


@transaction.atomic
def add_photo(event: E, *, upload, lat=None, lng=None, accuracy=None, violation: V | None = None, note: str = "",
              user=None):
    """Фото с обследования: координаты с телефона сохраняются у снимка и становятся точкой объекта на карте."""
    from django.core.files.base import ContentFile

    from delayu.models import DocumentFile
    from delayu.models_property_control import ControlPhoto
    from delayu.services.property_map import parse_point, save_point

    if event.status not in (E.Status.IN_PROGRESS, E.Status.ACT):
        raise ControlError("Фото добавляются при проведении мероприятия")
    if upload is None or upload.size > PHOTO_MAX:
        raise ControlError("Приложите фото до 15 МБ")
    head = upload.read(8)
    upload.seek(0)
    name = (upload.name or "").lower()
    if not name.endswith((".jpg", ".jpeg", ".png", ".heic")) or not head.startswith(PHOTO_SIGNATURES):
        raise ControlError("Поддерживаются фото JPEG, PNG и HEIC")
    point = parse_point(lat, lng) if lat not in (None, "") and lng not in (None, "") else None
    try:
        accuracy_m = min(int(float(accuracy)), 100000) if accuracy not in (None, "") else None
    except ValueError:
        accuracy_m = None
    number = event.photos.count() + 1
    document = DocumentFile(subsystem=event.subsystem, title=f"Фото {number} к мероприятию {event.number}"[:255],
                            doc_type=DocumentFile.DocType.ATTACHMENT,
                            uploaded_by=cw.author_or_admin(event.subsystem, user))
    document.file.save(f"control_{event.pk}_{number}{name[name.rfind('.'):]}", ContentFile(upload.read()), save=False)
    document.save()
    photo = ControlPhoto.objects.create(
        event=event, violation=violation, document=document, lat=point[0] if point else None,
        lng=point[1] if point else None, accuracy=accuracy_m, taken_at=timezone.now(), note=note[:255],
        author=user if getattr(user, "is_authenticated", False) else None,
    )
    if point and event.object_id and (accuracy_m is None or accuracy_m <= 100):
        save_point(event.object, *point, source="inspection", user=user)
    cw.log(event, f"Добавлено фото {number}" + (" с координатами" if point else ""), user=user, document=document)
    return photo


@transaction.atomic
def record_act(event: E, *, number: str, day: date, findings: str, user=None) -> E:
    if event.status != E.Status.IN_PROGRESS:
        raise ControlError("Акт составляется по проводимому мероприятию")
    if not number:
        raise ControlError("Укажите номер акта")
    if day < event.date_from:
        raise ControlError("Дата акта раньше начала мероприятия")
    event.act_number, event.act_date, event.findings = number, day, findings
    event.result = E.Result.VIOLATIONS if event.violations.exists() else E.Result.CLEAN
    event.status = E.Status.ACT if event.result == E.Result.VIOLATIONS else E.Status.CLOSED
    event.save(update_fields=["act_number", "act_date", "findings", "result", "status"])
    cw.log(event, f"Акт № {number}: {event.get_result_display().lower()}", user=user, day=day)
    return event


@transaction.atomic
def prescribe(violation: V, *, number: str, day: date, deadline: date, user=None) -> V:
    if violation.status != V.Status.FOUND:
        raise ControlError("Предписание выдаётся по выявленному нарушению")
    if violation.event.status != E.Status.ACT:
        raise ControlError("Сначала составьте акт")
    if deadline <= day:
        raise ControlError("Срок устранения должен быть позже даты предписания")
    violation.prescription_number, violation.prescription_date, violation.deadline = number, day, deadline
    violation.status = V.Status.PRESCRIBED
    violation.save(update_fields=["prescription_number", "prescription_date", "deadline", "status"])
    cw.log(violation.event, f"Предписание № {number} до {deadline:%d.%m.%Y}", user=user, day=day,
           note=violation.get_kind_display())
    return violation


@transaction.atomic
def fix(violation: V, *, day: date, note: str = "", user=None) -> V:
    if violation.status not in (V.Status.FOUND, V.Status.PRESCRIBED):
        raise ControlError("Нарушение уже закрыто")
    violation.status, violation.fixed_at, violation.note = V.Status.FIXED, day, note[:512]
    violation.save(update_fields=["status", "fixed_at", "note"])
    late = violation.deadline and day > violation.deadline
    cw.log(violation.event, f"Нарушение устранено{' с просрочкой' if late else ''}", user=user, day=day, note=note)
    return violation


@transaction.atomic
def refer(violation: V, *, to: str, day: date, user=None) -> V:
    if violation.status not in (V.Status.FOUND, V.Status.PRESCRIBED):
        raise ControlError("Нарушение уже закрыто")
    if not to:
        raise ControlError("Укажите, куда направлены материалы")
    violation.status, violation.referred_to, violation.referred_at = V.Status.REFERRED, to[:255], day
    violation.save(update_fields=["status", "referred_to", "referred_at"])
    cw.log(violation.event, f"Материалы направлены: {to}", user=user, day=day, note=violation.get_kind_display())
    return violation


@transaction.atomic
def close(event: E, *, day: date, user=None) -> E:
    if event.status != E.Status.ACT:
        raise ControlError("Завершается мероприятие с составленным актом")
    if event.violations.filter(status__in=(V.Status.FOUND, V.Status.PRESCRIBED)).exists():
        raise ControlError("Есть неустранённые нарушения: устраните или направьте материалы")
    event.status = E.Status.CLOSED
    event.save(update_fields=["status"])
    cw.log(event, "Мероприятие завершено", user=user, day=day)
    return event


@transaction.atomic
def cancel(event: E, *, day: date, reason: str, user=None) -> E:
    if event.status not in (E.Status.PLANNED, E.Status.IN_PROGRESS):
        raise ControlError("Отменяется только незавершённое мероприятие")
    if not reason:
        raise ControlError("Укажите причину отмены")
    event.status = E.Status.CANCELLED
    event.save(update_fields=["status"])
    cw.log(event, "Мероприятие отменено", user=user, day=day, note=reason)
    return event


def overdue_violations(subsystem, today: date | None = None):
    today = today or timezone.localdate()
    return V.objects.filter(event__subsystem=subsystem, status=V.Status.PRESCRIBED, deadline__lt=today)


def summary(subsystem) -> dict:
    qs = E.objects.filter(subsystem=subsystem)
    by_status = dict(qs.values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
    year = timezone.localdate().year
    year_qs = qs.filter(date_from__year=year)
    return {
        "statuses": [{"code": c, "label": label, "count": by_status.get(c, 0)} for c, label in E.Status.choices],
        "year_total": year_qs.count(),
        "year_violations": year_qs.filter(result=E.Result.VIOLATIONS).count(),
        "overdue": overdue_violations(subsystem).count(),
        "open_violations": V.objects.filter(event__subsystem=subsystem, status__in=(V.Status.FOUND, V.Status.PRESCRIBED)).count(),
    }


def document_context(event: E) -> dict:
    subj = event.subject
    return {
        "event": {
            "number": event.number, "kind": event.get_kind_display(), "scope": event.get_scope_display(),
            "basis": event.basis or "—", "erknm": event.erknm_number or "—", "date_from": event.date_from,
            "date_to": event.date_to, "act_number": event.act_number or "____", "act_date": event.act_date,
            "findings": event.findings or "—", "result": event.get_result_display() if event.result else "",
            "object": str(event.object) if event.object else "", "cadastral_number": event.cadastral_number or "—",
            "address": event.address or "—", "inspector": (event.assignee.get_full_name() or event.assignee.username)
            if event.assignee else "",
        },
        "subject": {"name": subj.name if subj else "не установлено", "inn": subj.inn if subj else ""},
        "violations": [
            {"n": n, "kind": v.get_kind_display(), "description": v.description, "area": v.area or "",
             "deadline": v.deadline, "number": v.prescription_number}
            for n, v in enumerate(event.violations.all(), start=1)
        ],
        "today": timezone.localdate(),
    }


def prescription_context(event: E) -> dict:
    ctx = document_context(event)
    prescribed = event.violations.exclude(prescription_number="").order_by("prescription_date", "pk")
    first = prescribed.first()
    ctx["prescription"] = {"number": first.prescription_number if first else "____",
                           "date": first.prescription_date if first else timezone.localdate()}
    ctx["violations"] = [row for row in ctx["violations"] if row["number"]] or ctx["violations"]
    return ctx


def events_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Мероприятия"
    ws.append(["Номер", "Вид контроля", "Мероприятие", "Плановое", "ЕРКНМ", "Объект", "Кадастровый номер", "Адрес",
               "Контролируемое лицо", "Срок с", "по", "Статус", "Акт", "Результат", "Нарушений", "Открытых"])
    qs = queryset.select_related("object", "subject").annotate(
        nv=Count("violations"), open_v=Count("violations", filter=Q(violations__status__in=(V.Status.FOUND, V.Status.PRESCRIBED)))
    )
    for e in qs:
        ws.append([e.number, e.get_scope_display(), e.get_kind_display(), "да" if e.planned else "", e.erknm_number,
                   e.object.reg_number if e.object else "", e.cadastral_number, e.address, str(e.subject or ""),
                   e.date_from, e.date_to, e.get_status_display(),
                   f"№ {e.act_number} от {e.act_date:%d.%m.%Y}" if e.act_date and e.act_number else "",
                   e.get_result_display() if e.result else "", e.nv, e.open_v])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

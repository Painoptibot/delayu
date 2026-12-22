"""Регламентные отчёты P09: расчёт следующего запуска, формирование файла, рассылка уведомлением и почтой."""

from __future__ import annotations

import calendar
import logging
from datetime import datetime, time, timedelta

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from delayu.models import (
    DocumentFile,
    Notification,
    PropertyReportRun,
    PropertyReportSubscription,
    RoleModulePermission,
    SubsystemMembership,
)
from delayu.services import property_query, property_reports
from delayu.services.access import membership_can

logger = logging.getLogger(__name__)

MODULE = "P09"
Sub = PropertyReportSubscription


def report_users(subsystem):
    """Пользователи подсистемы, которым доступны отчёты (просмотр P09) — допустимые получатели."""
    roles = RoleModulePermission.objects.filter(role__subsystem=subsystem, module__code=MODULE, can_view=True).values("role_id")
    users = {}
    qs = SubsystemMembership.objects.filter(subsystem=subsystem, role_id__in=roles, user__is_active=True).select_related("user")
    for m in qs.order_by("user__last_name", "user__username"):
        users.setdefault(m.user_id, m.user)
    return list(users.values())


def _membership(user, subsystem):
    if user is None:
        return None
    return SubsystemMembership.objects.filter(user=user, subsystem=subsystem).select_related("role", "user").first()


def _at(day, hour: int):
    return timezone.make_aware(datetime.combine(day, time(hour=min(max(hour, 0), 23))))


def next_run(sub: Sub, after: datetime | None = None) -> datetime:
    after = timezone.localtime(after or timezone.now())
    day = after.date()
    if sub.frequency == Sub.Frequency.DAILY:
        candidate = _at(day, sub.run_hour)
        return candidate if candidate > after else _at(day + timedelta(days=1), sub.run_hour)
    if sub.frequency == Sub.Frequency.WEEKLY:
        weekday = sub.weekday if sub.weekday in range(1, 8) else 1
        for shift in range(8):
            d = day + timedelta(days=shift)
            if d.isoweekday() == weekday and _at(d, sub.run_hour) > after:
                return _at(d, sub.run_hour)
    month_day = sub.month_day if sub.month_day in range(1, 32) else 1
    year, month = day.year, day.month
    for _ in range(2):
        d = day.replace(year=year, month=month, day=min(month_day, calendar.monthrange(year, month)[1]))
        if _at(d, sub.run_hour) > after:
            return _at(d, sub.run_hour)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    raise AssertionError("unreachable")


def _source(sub: Sub):
    """Возвращает (модуль, функция построения таблицы)."""
    if sub.query_id:
        q = sub.query
        entity = property_query.ENTITIES.get(q.entity)
        if entity is None:
            raise property_reports.ReportError("Сущность выборки больше не поддерживается")
        return entity.module, lambda today: property_query.run(sub.subsystem, q.entity, q.spec, q.name)
    report = property_reports.REPORTS.get(sub.report_code)
    if report is None:
        raise property_reports.ReportError("Форма не найдена в каталоге")

    def build(today):
        values, _, errors = property_reports.parse_params(report, sub.params or {}, today)
        if errors:
            raise property_reports.ReportError("; ".join(errors))
        return report.build(sub.subsystem, values)

    return report.module, build


def produce(sub: Sub, today=None):
    module, build = _source(sub)
    membership = _membership(sub.owner, sub.subsystem)
    if not (membership_can(membership, MODULE, "view") and membership_can(membership, module, "view")):
        raise property_reports.ReportError("У автора рассылки больше нет прав на эту форму")
    table = build(today or timezone.localdate())
    content, _ = property_reports.export(table, sub.fmt)
    return table, content


def _deliver(sub: Sub, run: PropertyReportRun, document: DocumentFile, rows: int) -> dict:
    from delayu.services.mail import send_mail_message

    link = f"/property/reports/runs/{run.pk}/"
    title = f"Отчёт «{sub.name}» сформирован"
    body = f"Строк: {rows}. Файл: {document.title}."
    allowed = {u.pk for u in report_users(sub.subsystem)}
    recipients = [u for u in sub.recipients.all() if u.pk in allowed]
    for user in recipients:
        Notification.objects.create(user=user, subsystem=sub.subsystem, title=title[:255], body=body, link=link)
    emails = sorted({u.email for u in recipients if u.email} | {e.strip() for e in sub.emails.replace(";", ",").split(",")
                                                                 if e.strip()})
    result = {"notified": len(recipients), "emails": emails}
    if emails:
        ok, err = send_mail_message(subsystem=sub.subsystem, to_addrs=emails, subject=title,
                                    body=f"{body}\nСкачать: {link}", event_code="property_report")
        result["mail"] = "отправлено" if ok else f"не отправлено: {err}"
    return result


def run_subscription(sub: Sub, *, now: datetime | None = None, author=None) -> PropertyReportRun:
    now = now or timezone.now()
    today = timezone.localtime(now).date()
    run = PropertyReportRun.objects.create(subscription=sub)
    try:
        with transaction.atomic():
            table, content = produce(sub, today)
            document = DocumentFile(subsystem=sub.subsystem, title=f"{sub.name} — {today:%d.%m.%Y}",
                                    doc_type=DocumentFile.DocType.OTHER, uploaded_by=author or sub.owner)
            document.file.save(f"report_{sub.pk}_{today:%Y%m%d}.{sub.fmt}", ContentFile(content), save=False)
            document.save()
            run.document, run.rows = document, len(table.rows)
            run.delivery = _deliver(sub, run, document, len(table.rows))
            run.message = table.title
            run.save()
    except Exception as exc:
        logger.exception("property report subscription %s failed", sub.pk)
        run.status, run.message = PropertyReportRun.Status.ERROR, str(exc)[:2000]
        run.save(update_fields=["status", "message"])
        if sub.owner_id:
            Notification.objects.create(user=sub.owner, subsystem=sub.subsystem, title=f"Отчёт «{sub.name}» не сформирован"[:255],
                                        body=str(exc)[:2000], link="/property/reports/subscriptions/", level=Notification.Level.WARNING)
    sub.last_run_at = now
    sub.next_run_at = next_run(sub, now)
    sub.save(update_fields=["last_run_at", "next_run_at"])
    return run


def run_due(now: datetime | None = None) -> list[PropertyReportRun]:
    now = now or timezone.now()
    runs = []
    for sub in Sub.objects.filter(is_active=True, next_run_at__isnull=True):
        sub.next_run_at = next_run(sub, now)
        sub.save(update_fields=["next_run_at"])
    for sub in Sub.objects.filter(is_active=True, next_run_at__lte=now).select_related("subsystem", "owner", "query"):
        runs.append(run_subscription(sub, now=now))
    return runs

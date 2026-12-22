"""Регламент контура: просрочки, хранение, окончание лицензии. Вызывается по расписанию, не с экрана."""
from datetime import timedelta

from django.utils import timezone

from delayu.models import CustomerLicense, Notification, Subsystem, SubsystemMembership, TaskItem
from delayu.services.audit import log_action
from delayu.services.retention import retention_expired


def run_for_subsystem(subsystem) -> dict:
    today = timezone.now().date()
    overdue = TaskItem.objects.filter(
        subsystem=subsystem,
        completed_at__isnull=True,
        due_date__isnull=False,
        due_date__lt=today,
    ).select_related("assignee")
    notified = 0
    for task in overdue:
        if not task.assignee_id:
            continue
        title = f"Просрочена задача: {task.title}"
        if Notification.objects.filter(
            user_id=task.assignee_id,
            subsystem=subsystem,
            title=title,
            created_at__date=today,
        ).exists():
            continue
        Notification.objects.create(
            user_id=task.assignee_id,
            subsystem=subsystem,
            title=title,
            body="Срок задачи прошёл. Регламент отметил её без открытия экрана.",
            level=Notification.Level.WARNING,
        )
        notified += 1
    expired_cases = retention_expired(subsystem)
    if expired_cases:
        log_action(
            None,
            subsystem,
            "retention.expired",
            "CaseFile",
            "",
            {"count": expired_cases},
        )
    soon = today + timedelta(days=30)
    licenses = CustomerLicense.objects.filter(
        subsystem=subsystem,
        status=CustomerLicense.Status.ACTIVE,
        valid_until__isnull=False,
        valid_until__lte=soon,
    )
    license_warnings = 0
    admins = SubsystemMembership.objects.filter(subsystem=subsystem, role__code__iexact="admin")
    for lic in licenses:
        for membership in admins:
            title = f"Лицензия {lic.number} заканчивается {lic.valid_until:%d.%m.%Y}"
            if Notification.objects.filter(
                user_id=membership.user_id,
                subsystem=subsystem,
                title=title,
                created_at__date=today,
            ).exists():
                continue
            Notification.objects.create(
                user_id=membership.user_id,
                subsystem=subsystem,
                title=title,
                body="Срок лицензии или поддержки подходит к концу.",
                level=Notification.Level.WARNING,
            )
            license_warnings += 1
    from django.core.cache import cache

    cache.set(
        f"contour-schedule:{subsystem.pk}",
        {
            "at": timezone.now().isoformat(),
            "overdue_notified": notified,
            "retention_expired": expired_cases,
            "license_warnings": license_warnings,
        },
        timeout=60 * 60 * 24 * 14,
    )
    return {
        "overdue_notified": notified,
        "retention_expired": expired_cases,
        "license_warnings": license_warnings,
    }


def run_all() -> list[dict]:
    rows = []
    for subsystem in Subsystem.objects.filter(status="active"):
        rows.append({"code": subsystem.code, **run_for_subsystem(subsystem)})
    return rows

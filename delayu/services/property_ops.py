"""Операционная очередь контура «АИС Имущество»: дедупликация задач, исполнение, сводка и пересборка."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from delayu.models_property_ops import PropertyOpsQueue

QK = PropertyOpsQueue.Kind
QS = PropertyOpsQueue.Status


class PropertyOpsError(ValueError):
    pass


def _open_statuses():
    return (QS.OPEN, QS.IN_PROGRESS)


@transaction.atomic
def upsert_item(
    subsystem,
    kind: str,
    fingerprint: str,
    *,
    title: str,
    body: str = "",
    url: str = "",
    priority: int | None = None,
    due_date: date | None = None,
    object=None,
    contract=None,
    payment=None,
    subject=None,
    exchange=None,
    payload: dict | None = None,
) -> PropertyOpsQueue:
    """Создаёт или обновляет открытую задачу по ключу дедупликации."""
    if not fingerprint:
        raise PropertyOpsError("Не задан ключ дедупликации задачи")
    if kind not in QK.values:
        raise PropertyOpsError(f"Неизвестный вид задачи: {kind}")
    defaults = {
        "kind": kind,
        "title": title[:255],
        "body": body,
        "url": url[:255],
        "priority": priority if priority is not None else PropertyOpsQueue.Priority.NORMAL,
        "due_date": due_date,
        "payload": payload or {},
        "object": object,
        "contract": contract,
        "payment": payment,
        "subject": subject,
        "exchange": exchange,
        "status": QS.OPEN,
    }
    item, created = PropertyOpsQueue.objects.select_for_update().get_or_create(
        subsystem=subsystem, fingerprint=fingerprint[:64], defaults=defaults,
    )
    if created:
        return item
    if item.status in (QS.DONE, QS.DISMISSED):
        item.status = QS.OPEN
        item.resolved_at = None
        item.resolved_by = None
        item.resolution = ""
        item.assignee = None
    for field, value in defaults.items():
        if field == "status":
            continue
        setattr(item, field, value)
    item.save()
    return item


@transaction.atomic
def resolve(item: PropertyOpsQueue, *, user=None, resolution: str = "", dismiss: bool = False) -> PropertyOpsQueue:
    item = PropertyOpsQueue.objects.select_for_update().get(pk=item.pk)
    if item.status in (QS.DONE, QS.DISMISSED):
        raise PropertyOpsError("Задача уже закрыта")
    if not resolution.strip() and not dismiss:
        raise PropertyOpsError("Укажите текст решения или отклоните без пояснения")
    item.status = QS.DISMISSED if dismiss else QS.DONE
    item.resolution = resolution[:512]
    item.resolved_at = timezone.now()
    item.resolved_by = user if getattr(user, "is_authenticated", False) else None
    item.save(update_fields=["status", "resolution", "resolved_at", "resolved_by", "updated_at"])
    return item


@transaction.atomic
def take(item: PropertyOpsQueue, user) -> PropertyOpsQueue:
    if not getattr(user, "is_authenticated", False):
        raise PropertyOpsError("Назначить исполнителя может только авторизованный пользователь")
    item = PropertyOpsQueue.objects.select_for_update().get(pk=item.pk)
    if item.status == QS.DONE:
        raise PropertyOpsError("Закрытую задачу нельзя взять в работу")
    item.assignee = user
    item.status = QS.IN_PROGRESS
    item.save(update_fields=["assignee", "status", "updated_at"])
    return item


def open_qs(subsystem, kind: str | None = None, mine=None, user=None):
    qs = PropertyOpsQueue.objects.filter(subsystem=subsystem, status__in=_open_statuses())
    if kind:
        qs = qs.filter(kind=kind)
    if mine and user is not None and getattr(user, "is_authenticated", False):
        qs = qs.filter(assignee=user)
    return qs.select_related("object", "contract", "payment", "subject", "exchange", "assignee")


def counts(subsystem) -> dict:
    rows = (
        PropertyOpsQueue.objects.filter(subsystem=subsystem, status__in=_open_statuses())
        .values("kind").annotate(n=Count("pk"))
    )
    by_kind = {row["kind"]: row["n"] for row in rows}
    total = sum(by_kind.values())
    return {"total": total, "by_kind": by_kind, "kinds": [
        {"code": code, "label": label, "count": by_kind.get(code, 0)} for code, label in QK.choices
    ]}


def refresh_all(subsystem, *, today: date | None = None, user=None) -> dict:
    """Пересобирает очередь сканерами доменных модулей (без закрытия вручную поставленных задач)."""
    today = today or timezone.localdate()
    from delayu.services import property_geo as geo
    from delayu.services import property_ops_actions as actions
    from delayu.services import (
        property_ops_control as ctl,
    )
    from delayu.services import (
        property_ops_extra as extra,
    )
    from delayu.services import (
        property_ops_finance as fin,
    )
    from delayu.services import (
        property_ops_holder as holder,
    )
    from delayu.services import (
        property_ops_legal as legal,
    )
    from delayu.services import (
        property_ops_registry as reg,
    )

    stats: dict[str, int | defaultdict] = defaultdict(int)
    runners = [
        ("egrn_diff", lambda: reg.scan_egrn_diffs(subsystem)),
        ("no_cadastre", lambda: reg.scan_no_cadastre(subsystem)),
        ("contract_gap", lambda: fin.scan_contract_gaps(subsystem, today)),
        ("lost_payment", lambda: fin.scan_lost_payments(subsystem)),
        ("indexation", lambda: fin.scan_indexation_due(subsystem, today)),
        ("control_followup", lambda: ctl.scan_control_followups(subsystem, today)),
        ("free_fund", lambda: ctl.scan_free_fund(subsystem, today)),
        ("fssp", lambda: legal.scan_fssp(subsystem)),
        ("restr_break", lambda: legal.scan_restr_breaks(subsystem, today)),
        ("holder_inv", lambda: holder.scan_missing_answers(subsystem)),
        ("cost_mismatch", lambda: holder.cost_mismatch_scan(subsystem)),
        ("publication", lambda: extra.scan_publications(subsystem, today)),
        ("smp_review", lambda: extra.scan_smp_review(subsystem, today)),
        ("appeal_sla", lambda: extra.scan_appeal_sla(subsystem, today)),
        ("actual_use", lambda: fin.scan_actual_use(subsystem, today)),
        ("installment", lambda: actions.scan_installment_breach(subsystem, today)),
        ("family_match", lambda: extra.scan_family_match(subsystem, today)),
        ("bankruptcy", lambda: legal.scan_bankruptcy(subsystem)),
        ("geo_check", lambda: geo.scan_geo(subsystem)),
        ("esuond", lambda: 0),
        ("interagency", lambda: 0),
    ]
    for key, fn in runners:
        try:
            stats[key] = fn()
        except Exception as exc:
            stats[f"{key}_error"] = str(exc)[:255]
    stats["day"] = today.isoformat()
    return dict(stats)
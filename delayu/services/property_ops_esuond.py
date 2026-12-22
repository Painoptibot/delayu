"""Обмен с ЕСУОНД (эмулятор): выгрузка снимка реестра и квитирование пакетов."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from delayu.models_property import PropertyObject
from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.models_property_ops import PropertyEsuondBatch, PropertyOpsQueue
from delayu.services import property_ops as ops

B = PropertyEsuondBatch


class EsuondOpsError(ops.PropertyOpsError):
    pass


def build_export(subsystem) -> B:
    """Формирует JSON-снимок реестра и договоров для эмулятора ЕСУОНД."""
    objects = PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
    contracts = LeaseContract.objects.filter(subsystem=subsystem).exclude(status=LeaseContract.Status.ARCHIVE)
    accruals = PropertyAccrual.objects.filter(contract__subsystem=subsystem)
    sample_objects = list(objects.values("reg_number", "cadastral_number", "name", "kind")[:5])
    sample_contracts = list(contracts.values("number", "kind", "status")[:5])
    payload = {
        "subsystem": str(subsystem),
        "generated_at": timezone.now().isoformat(),
        "objects": {"count": objects.count(), "sample": sample_objects},
        "contracts": {"count": contracts.count(), "sample": sample_contracts},
        "accruals": {"count": accruals.count()},
    }
    batch = B.objects.create(
        subsystem=subsystem, direction=B.Direction.EXPORT, status=B.Status.DRAFT,
        period=timezone.localdate().strftime("%Y-%m"),
        counts={"objects": payload["objects"]["count"], "contracts": payload["contracts"]["count"],
                "accruals": payload["accruals"]["count"]},
        payload=payload,
    )
    ops.upsert_item(
        subsystem, PropertyOpsQueue.Kind.ESUOND, f"esuond:{batch.pk}",
        title="Пакет выгрузки в ЕСУОНД",
        body=f"Объектов: {payload['objects']['count']}, договоров: {payload['contracts']['count']}",
        url="",
        payload={"batch_id": batch.pk},
    )
    return batch


@transaction.atomic
def send_batch(batch: B, *, user=None) -> B:
    batch = B.objects.select_for_update().get(pk=batch.pk)
    if batch.status != B.Status.DRAFT:
        raise EsuondOpsError("Отправляется только черновик пакета")
    batch.status = B.Status.SENT
    batch.author = user or batch.author
    batch.save(update_fields=["status", "author"])
    return batch


@transaction.atomic
def accept_batch(batch: B, *, response: dict | None = None) -> B:
    batch = B.objects.select_for_update().get(pk=batch.pk)
    if batch.status not in (B.Status.SENT, B.Status.DRAFT):
        raise EsuondOpsError("Квитировать можно только отправленный пакет")
    batch.status = B.Status.ACCEPTED
    batch.response = response or {"status": "accepted", "at": timezone.now().isoformat()}
    batch.finished_at = timezone.now()
    batch.save(update_fields=["status", "response", "finished_at"])
    PropertyOpsQueue.objects.filter(
        subsystem=batch.subsystem, fingerprint=f"esuond:{batch.pk}",
    ).update(status=PropertyOpsQueue.Status.DONE, resolution="Пакет принят ЕСУОНД")
    return batch


@transaction.atomic
def reject_batch(batch: B, *, reason: str, response: dict | None = None) -> B:
    if not reason.strip():
        raise EsuondOpsError("Укажите причину отклонения")
    batch = B.objects.select_for_update().get(pk=batch.pk)
    batch.status = B.Status.REJECTED
    batch.response = response or {"status": "rejected", "reason": reason, "at": timezone.now().isoformat()}
    batch.finished_at = timezone.now()
    batch.save(update_fields=["status", "response", "finished_at"])
    ops.upsert_item(
        batch.subsystem, PropertyOpsQueue.Kind.ESUOND, f"esuond:rej:{batch.pk}",
        title="Пакет ЕСУОНД отклонён",
        body=reason[:500],
        payload={"batch_id": batch.pk},
        priority=PropertyOpsQueue.Priority.HIGH,
    )
    return batch
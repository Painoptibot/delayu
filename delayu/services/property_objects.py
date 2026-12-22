"""Операции над объектами реестра: включение, изменение, исключение."""

from __future__ import annotations

from datetime import date

from django.db import transaction
from django.utils import timezone

from delayu.models_property import (
    PropertyBasisDocument,
    PropertyDisposal,
    PropertyLegalState,
    PropertyObject,
    PropertySubject,
)
from delayu.services import property_history
from delayu.services.property_registry import next_reg_number, subsection_for


def _empty(value) -> bool:
    return value is None or value is False or value == ""


def basis_from_data(subsystem, data: dict) -> PropertyBasisDocument | None:
    """Создаёт документ-основание из полей basis_* формы; без номера и даты — None."""
    if not (data.get("basis_number") or data.get("basis_date")):
        return None
    return PropertyBasisDocument.objects.create(
        subsystem=subsystem,
        kind=data.get("basis_kind") or PropertyBasisDocument.Kind.RESOLUTION,
        number=data.get("basis_number") or "",
        date=data.get("basis_date"),
        issuer=data.get("basis_issuer") or "",
        title=data.get("basis_title") or "",
    )


@transaction.atomic
def include_object(
    subsystem,
    *,
    kind: str,
    fields: dict,
    attrs: dict,
    included_at: date,
    basis: PropertyBasisDocument | None = None,
    author=None,
    legacy_id: str = "",
) -> PropertyObject:
    subsection = subsection_for(kind)
    obj = PropertyObject(
        subsystem=subsystem,
        kind=kind,
        subsection=subsection,
        reg_number=next_reg_number(subsystem, subsection),
        included_at=included_at,
        attrs={k: v for k, v in attrs.items() if not _empty(v)},
        created_by=author,
        legacy_id=legacy_id,
        **fields,
    )
    obj.save()
    property_history.record_initial(obj, included_at, basis=basis, author=author)
    return obj


def change_object(
    obj: PropertyObject,
    *,
    fields: dict,
    attrs: dict,
    effective: date,
    basis=None,
    author=None,
    note: str = "",
):
    changes = {}
    for name, value in fields.items():
        key = f"{name}_id" if name in ("holder", "parent") else name
        changes[key] = value.pk if hasattr(value, "pk") else value
    for code, value in attrs.items():
        changes[property_history.ATTR_PREFIX + code] = None if _empty(value) else value
    return property_history.apply_change(obj, changes, effective, basis=basis, author=author, note=note)


@transaction.atomic
def exclude_object(obj: PropertyObject, *, kind: str, day: date, basis=None, author=None, note="") -> PropertyDisposal:
    if obj.status == PropertyObject.Status.EXCLUDED:
        raise property_history.HistoryError("Объект уже исключён из реестра")
    if day < obj.included_at:
        raise property_history.HistoryError("Дата исключения раньше даты включения")
    disposal = PropertyDisposal.objects.create(
        object=obj, kind=kind, date=day, basis=basis, note=note, author=author
    )
    last = obj.versions.filter(valid_to__isnull=True).first()
    if last and last.valid_from <= day:
        last.valid_to = day
        last.save(update_fields=["valid_to"])
    for related in (obj.rights, obj.encumbrances, obj.legal_states):
        related.filter(date_to__isnull=True).update(date_to=day, termination_basis=basis)
    obj.status = PropertyObject.Status.EXCLUDED
    obj.excluded_at = day
    obj.save(update_fields=["status", "excluded_at", "updated_at"])
    return disposal


def rights_on(obj: PropertyObject, day: date):
    return [r for r in obj.rights.select_related("holder", "basis") if r.active_on(day)]


def encumbrances_on(obj: PropertyObject, day: date):
    return [e for e in obj.encumbrances.select_related("beneficiary", "basis") if e.active_on(day)]


def legal_states_on(obj: PropertyObject, day: date) -> list[PropertyLegalState]:
    return [s for s in obj.legal_states.select_related("basis") if s.active_on(day)]


SUBJECT_TRACKED = ("kind", "legal_form", "name", "short_name", "inn", "kpp", "ogrn", "legal_address", "postal_address")


def save_subject(subject: PropertySubject, *, effective: date | None = None, author=None, note: str = "") -> PropertySubject:
    """Сохраняет субъект; при смене реквизитов прежние значения уходят в историю."""
    from delayu.models_property import PropertySubjectVersion

    with transaction.atomic():
        if subject.pk:
            old = PropertySubject.objects.select_for_update().get(pk=subject.pk)
            changed = [f for f in SUBJECT_TRACKED if getattr(old, f) != getattr(subject, f)]
            if changed:
                PropertySubjectVersion.objects.create(
                    subject=subject,
                    valid_to=effective or timezone.localdate(),
                    data={f: getattr(old, f) for f in SUBJECT_TRACKED},
                    changed_fields=changed,
                    note=note,
                    author=author,
                )
        subject.save()
    return subject


def subject_history_rows(subject: PropertySubject) -> list[dict]:
    rows = []
    newer = {f: getattr(subject, f) for f in SUBJECT_TRACKED}
    for version in subject.versions.select_related("author"):
        changes = []
        for field in version.changed_fields:
            label = str(PropertySubject._meta.get_field(field).verbose_name)
            changes.append({"label": label, "old": version.data.get(field) or "—", "new": newer.get(field) or "—"})
        rows.append({"version": version, "changes": changes})
        newer = version.data
    return rows


def find_subject_duplicates(subsystem, *, inn: str = "", ogrn: str = "", exclude_pk=None):
    qs = PropertySubject.objects.filter(subsystem=subsystem)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    from django.db.models import Q

    cond = Q()
    if inn:
        cond |= Q(inn=inn)
    if ogrn:
        cond |= Q(ogrn=ogrn)
    if not cond:
        return qs.none()
    return qs.filter(cond)

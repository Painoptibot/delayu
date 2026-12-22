"""История карточки объекта реестра: версии на интервалах, чтение «на дату», ретро-правки.

Версия хранит плоский снимок отслеживаемых полей; атрибуты вида объекта лежат
под ключами «attrs.<код>». Интервалы версий одного объекта не пересекаются и
идут без разрывов: valid_to версии равен valid_from следующей, у последней — None.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction

from delayu.models_property import PropertyObject, PropertyVersion
from delayu.services.property_registry import attr_display, attr_label

TRACKED_FIELDS = (
    "name",
    "address",
    "cadastral_number",
    "oktmo",
    "okof",
    "purpose",
    "area",
    "length_m",
    "in_treasury",
    "parent_id",
    "holder_id",
)
DECIMAL_FIELDS = frozenset({"area", "length_m"})
ATTR_PREFIX = "attrs."


class HistoryError(ValueError):
    pass


def _plain(value):
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, date):
        return value.isoformat()
    return value


def snapshot(obj: PropertyObject) -> dict:
    data = {name: _plain(getattr(obj, name)) for name in TRACKED_FIELDS}
    for code, value in (obj.attrs or {}).items():
        data[ATTR_PREFIX + code] = _plain(value)
    return data


def normalize_changes(changes: dict) -> dict:
    return {key: _plain(value) for key, value in changes.items()}


def _apply_to_object(obj: PropertyObject, data: dict) -> None:
    attrs = {}
    for key, value in data.items():
        if key.startswith(ATTR_PREFIX):
            if value not in (None, ""):
                attrs[key[len(ATTR_PREFIX):]] = value
        elif key in DECIMAL_FIELDS:
            setattr(obj, key, Decimal(value) if value not in (None, "") else None)
        else:
            setattr(obj, key, value)
    obj.attrs = attrs


def record_initial(obj: PropertyObject, valid_from: date, *, basis=None, author=None, note="") -> PropertyVersion:
    return PropertyVersion.objects.create(
        object=obj,
        valid_from=valid_from,
        data=snapshot(obj),
        changed_fields=[],
        basis=basis,
        author=author,
        note=note or "Включение в реестр",
    )


def version_on(obj: PropertyObject, day: date) -> PropertyVersion | None:
    return (
        obj.versions.filter(valid_from__lte=day)
        .exclude(valid_to__lte=day)
        .order_by("-valid_from", "-pk")
        .first()
    )


def state_on(obj: PropertyObject, day: date) -> dict | None:
    version = version_on(obj, day)
    return dict(version.data) if version else None


@transaction.atomic
def apply_change(
    obj: PropertyObject,
    changes: dict,
    effective: date,
    *,
    basis=None,
    author=None,
    note: str = "",
) -> PropertyVersion | None:
    """Вносит изменения, действующие с даты effective.

    Если дата в прошлом, изменённые поля распространяются на более поздние
    версии до первого их собственного изменения этого поля.
    Возвращает версию, начинающуюся с effective, или None, если менять нечего.
    """
    obj = PropertyObject.objects.select_for_update().get(pk=obj.pk)
    versions = list(obj.versions.order_by("valid_from", "pk"))
    if not versions:
        raise HistoryError("У объекта нет начальной версии")
    if effective < versions[0].valid_from:
        raise HistoryError(
            f"Дата изменения раньше даты включения в реестр ({versions[0].valid_from:%d.%m.%Y})"
        )
    if obj.excluded_at and effective >= obj.excluded_at:
        raise HistoryError("Объект исключён из реестра на эту дату")

    changes = normalize_changes(changes)
    idx = next(
        i for i, v in enumerate(versions)
        if v.valid_from <= effective and (v.valid_to is None or effective < v.valid_to)
    )
    covering = versions[idx]
    delta = {k: v for k, v in changes.items() if covering.data.get(k) != v}
    if not delta:
        return None
    old_values = {k: covering.data.get(k) for k in delta}

    if covering.valid_from == effective:
        target = covering
        target.data = {**covering.data, **delta}
        target.changed_fields = sorted(set(target.changed_fields) | set(delta))
        if basis is not None:
            target.basis = basis
        if note:
            target.note = note
        target.author = author or target.author
        target.save(update_fields=["data", "changed_fields", "basis", "note", "author"])
    else:
        target = PropertyVersion.objects.create(
            object=obj,
            valid_from=effective,
            valid_to=covering.valid_to,
            data={**covering.data, **delta},
            changed_fields=sorted(delta),
            basis=basis,
            author=author,
            note=note,
        )
        covering.valid_to = effective
        covering.save(update_fields=["valid_to"])

    propagating = dict(delta)
    for later in versions[idx + 1:]:
        if not propagating:
            break
        updated = False
        for key in list(propagating):
            if later.data.get(key) == old_values[key]:
                later.data[key] = propagating[key]
                updated = True
            else:
                propagating.pop(key)
        if updated:
            later.save(update_fields=["data"])

    current = obj.versions.filter(valid_to__isnull=True).order_by("-valid_from").first()
    _apply_to_object(obj, current.data)
    obj.save()
    return target


def field_label(obj: PropertyObject, key: str) -> str:
    if key.startswith(ATTR_PREFIX):
        return attr_label(obj.kind, key[len(ATTR_PREFIX):])
    name = key.removesuffix("_id")
    return str(PropertyObject._meta.get_field(name).verbose_name)


def display_value(obj: PropertyObject, key: str, value) -> str:
    if value in (None, ""):
        return "—"
    if key.startswith(ATTR_PREFIX):
        return attr_display(obj.kind, key[len(ATTR_PREFIX):], value) or "—"
    if key == "in_treasury":
        return "да" if value else "нет"
    if key == "holder_id":
        from delayu.models_property import PropertySubject

        return str(PropertySubject.objects.filter(pk=value).first() or value)
    if key == "parent_id":
        return str(PropertyObject.objects.filter(pk=value).first() or value)
    return str(value)


def history_rows(obj: PropertyObject) -> list[dict]:
    rows = []
    previous = None
    for version in obj.versions.select_related("basis", "author").order_by("valid_from", "pk"):
        changes = []
        if previous is not None:
            for key in version.changed_fields or []:
                changes.append({
                    "label": field_label(obj, key),
                    "old": display_value(obj, key, previous.data.get(key)),
                    "new": display_value(obj, key, version.data.get(key)),
                })
        rows.append({"version": version, "changes": changes})
        previous = version
    rows.reverse()
    return rows

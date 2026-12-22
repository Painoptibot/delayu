"""Выписка из реестра муниципального имущества (DOCX) с регистрацией в журнале."""

from __future__ import annotations

from datetime import date

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from delayu.models import DocumentFile
from delayu.models_property import PropertyExtract, PropertyObject
from delayu.services import property_history as history
from delayu.services import property_templates
from delayu.services.property_objects import encumbrances_on, legal_states_on, rights_on
from delayu.services.property_registry import SUBSECTIONS, kind_attrs

ORG_TITLE = property_templates.ORG_TITLE


class ExtractError(ValueError):
    pass


def _money(value) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")


def object_rows(obj: PropertyObject, day: date) -> list[tuple[str, str]]:
    state = history.state_on(obj, day)
    if state is None:
        raise ExtractError(f"Объект {obj.reg_number} не числится в реестре на {day:%d.%m.%Y}")

    def val(key):
        return history.display_value(obj, key, state.get(key))

    rows = [
        ("Реестровый номер", obj.reg_number),
        ("Подраздел реестра", f"{obj.subsection}. {SUBSECTIONS[obj.subsection]}"),
        ("Вид объекта", obj.get_kind_display()),
        ("Наименование", val("name")),
        ("Назначение / вид разрешённого использования", val("purpose")),
        ("Адрес (местоположение)", val("address")),
    ]
    if obj.subsection.startswith("1."):
        rows += [
            ("Кадастровый номер", val("cadastral_number")),
            ("Площадь, кв. м", val("area")),
        ]
        if state.get("length_m"):
            rows.append(("Протяжённость, м", val("length_m")))
    for attr in kind_attrs(obj.kind):
        key = history.ATTR_PREFIX + attr.code
        if state.get(key) not in (None, ""):
            rows.append((attr.label, val(key)))

    values = {}
    for value in obj.values.filter(date__lte=day).order_by("kind", "-date"):
        values.setdefault(value.kind, value)
    for value in values.values():
        text = f"{_money(value.amount)} руб. на {value.date:%d.%m.%Y}"
        if value.depreciation is not None:
            text += f", амортизация {_money(value.depreciation)} руб."
        rows.append((value.get_kind_display(), text))

    rights = rights_on(obj, day)
    rows.append((
        "Правообладатель, вид права",
        "; ".join(
            f"{r.holder} — {r.get_kind_display()}{f' ({r.share})' if r.share else ''}, с {r.date_from:%d.%m.%Y}"
            + (f", основание: {r.basis}" if r.basis else "")
            for r in rights
        ) or ("Казна муниципального образования" if state.get("in_treasury") else "—"),
    ))
    rows.append((
        "Ограничения (обременения)",
        "; ".join(
            f"{e.get_kind_display()}{f' в пользу {e.beneficiary}' if e.beneficiary else ''}, с {e.date_from:%d.%m.%Y}"
            + (f" по {e.date_to:%d.%m.%Y}" if e.date_to else "")
            for e in encumbrances_on(obj, day)
        ) or "не зарегистрированы",
    ))
    states = legal_states_on(obj, day)
    if states:
        rows.append(("Правовое состояние", "; ".join(s.get_kind_display() for s in states)))
    initial = obj.versions.order_by("valid_from").first()
    rows.append((
        "Дата и основание включения в реестр",
        f"{obj.included_at:%d.%m.%Y}" + (f", {initial.basis}" if initial and initial.basis else ""),
    ))
    return rows


def extract_context(extract_number: str, day: date, objects: list[PropertyObject], recipient: str, purpose: str) -> dict:
    rows = []
    for index, obj in enumerate(objects, start=1):
        if len(objects) > 1:
            rows.append({"label": f"{index}. Объект", "value": f"{obj.reg_number} {obj.name}"})
        rows.extend({"label": label, "value": value or "—"} for label, value in object_rows(obj, day))
    return {
        "number": extract_number,
        "on_date": day,
        "issued": timezone.localdate(),
        "recipient": recipient,
        "purpose": purpose,
        "org_title": ORG_TITLE,
        "rows": rows,
        "objects": [{"reg_number": o.reg_number, "name": o.name} for o in objects],
    }


def render_extract(subsystem, extract_number: str, day: date, objects, recipient: str = "", purpose: str = "") -> bytes:
    return property_templates.render(
        subsystem, "property_extract", extract_context(extract_number, day, objects, recipient, purpose)
    )


@transaction.atomic
def issue_extract(subsystem, objects: list[PropertyObject], *, day: date, user, recipient="", purpose="") -> PropertyExtract:
    from delayu.services.property_registry import next_extract_number

    if not objects:
        raise ExtractError("Не выбраны объекты")
    for obj in objects:
        if history.version_on(obj, day) is None:
            raise ExtractError(f"Объект {obj.reg_number} не числится в реестре на {day:%d.%m.%Y}")
    number = next_extract_number(subsystem, timezone.localdate().year)
    content = render_extract(subsystem, number, day, objects, recipient, purpose)
    document = DocumentFile(
        subsystem=subsystem,
        title=f"Выписка из реестра № {number}",
        doc_type=DocumentFile.DocType.OTHER,
        uploaded_by=user,
    )
    document.file.save(f"vypiska_{number}.docx", ContentFile(content), save=False)
    document.save()
    extract = PropertyExtract.objects.create(
        subsystem=subsystem, number=number, on_date=day, recipient=recipient, purpose=purpose,
        document=document, author=user,
    )
    extract.items.set(objects)
    from delayu.models import PropertyDocument
    from delayu.services.property_docs import create_document

    create_document(subsystem, user, direction=PropertyDocument.Direction.OUT, category=PropertyDocument.Category.EXTRACT,
                    title=f"Выписка из реестра муниципального имущества № {number}",
                    summary=f"Сведения на {day:%d.%m.%Y}; объектов: {len(objects)}" + (f"; цель: {purpose}" if purpose else ""),
                    counterparty=recipient, property_object=objects[0] if len(objects) == 1 else None, file=document)
    return extract

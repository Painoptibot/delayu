"""Глобальный поиск платформы по контуру «АИС Имущество»."""

from __future__ import annotations

from django.db.models import Q

from delayu.models_property import (
    PropertyObject,
    PropertyPrevRecordCase,
    PropertySubject,
)


def property_global_search(subsystem, query: str, *, limit: int = 20, user=None) -> list[dict]:
    from delayu.services.access import user_can
    from delayu.services.privacy import mask_value, user_may_view_pii

    results = []
    if user is None or user_can(user, "P01", "view"):
        objects = PropertyObject.objects.filter(subsystem=subsystem).filter(
            Q(reg_number__icontains=query)
            | Q(cadastral_number__icontains=query)
            | Q(name__icontains=query)
            | Q(address__icontains=query)
            | Q(legacy_id=query)
        ).order_by("status", "reg_number")
        for obj in objects[:limit]:
            results.append({
                "type": "property_object",
                "type_label": "Объект реестра" if obj.status == PropertyObject.Status.ACTIVE else "Объект (исключён)",
                "id": obj.pk,
                "title": f"{obj.reg_number} — {obj.name}",
                "url_name": "property-object-detail",
            })
        cases = PropertyPrevRecordCase.objects.filter(subsystem=subsystem).filter(
            Q(number__icontains=query) | Q(cadastral_number__icontains=query)
        )
        for case in cases[: max(3, limit // 4)]:
            results.append({
                "type": "property_prev_case",
                "type_label": "Ранее учтённый объект",
                "id": case.pk,
                "title": f"{case.number} — {case.cadastral_number}",
                "url_name": "property-prev-detail",
            })
    if user is None or user_can(user, "P02", "view"):
        allow_pii = user_may_view_pii(user) if user else False
        subjects = PropertySubject.objects.filter(subsystem=subsystem).filter(
            Q(name__icontains=query) | Q(short_name__icontains=query) | Q(inn=query) | Q(ogrn=query)
        )
        for subject in subjects[: max(5, limit // 2)]:
            name = str(subject)
            if subject.kind == PropertySubject.Kind.PERSON and not allow_pii:
                name = mask_value(name, 1)
            results.append({
                "type": "property_subject",
                "type_label": "Субъект",
                "id": subject.pk,
                "title": f"{name}{f' (ИНН {subject.inn})' if subject.inn else ''}",
                "url_name": "property-subject-detail",
            })
    return results[:limit]

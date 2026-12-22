"""Единый реестр объектов платформы (#7) — поиск и deep-link."""
from django.db.models import Q
from django.urls import NoReverseMatch, Resolver404, resolve, reverse

from delayu.models import CaseFile, Correspondence, DocumentFile, TaskItem


OBJECT_TYPES = {
    "case": {"model": CaseFile, "label": "Дело", "url": "platform-case-detail"},
    "task": {"model": TaskItem, "label": "Задача", "url": "platform-task-edit"},
    "correspondence": {"model": Correspondence, "label": "Корреспонденция", "url": "platform-correspondence-detail"},
    "document": {"model": DocumentFile, "label": "Документ", "url": "platform-documents"},
}


def search_hit_url(hit: dict) -> str:
    """Адрес карточки из подсказки поиска. Списки открываются через ?open=."""
    url_name = hit.get("url_name") or ""
    object_id = hit.get("id")
    if not url_name or object_id is None:
        return ""
    try:
        if hit.get("open_on_list") or hit.get("type") == "document":
            url = reverse(url_name) + f"?open={object_id}"
        else:
            url = reverse(url_name, kwargs={"pk": object_id})
    except NoReverseMatch:
        try:
            url = reverse(url_name)
        except NoReverseMatch:
            return ""
    path = url.split("?", 1)[0]
    try:
        resolve(path)
    except Resolver404:
        return ""
    return url


def global_search(subsystem, query: str, *, limit: int = 20, user=None):
    q = (query or "").strip()
    if len(q) < 2:
        return []
    if getattr(subsystem, "industry_template", None) == "uzhv":
        from delayu.services.uzhv_search import uzhv_global_search

        return uzhv_global_search(subsystem, q, limit=limit, user=user)
    if getattr(subsystem, "industry_template", None) == "property":
        from delayu.services.property_search import property_global_search

        return property_global_search(subsystem, q, limit=limit, user=user)
    results = []
    for kind, meta in OBJECT_TYPES.items():
        model = meta["model"]
        qs = model.objects.filter(subsystem=subsystem)
        if kind == "case":
            qs = qs.filter(Q(number__icontains=q) | Q(title__icontains=q))
        elif kind == "task":
            qs = qs.filter(Q(title__icontains=q) | Q(description__icontains=q))
        elif kind == "correspondence":
            qs = qs.filter(
                Q(reg_number__icontains=q) | Q(subject__icontains=q) | Q(counterparty__icontains=q)
            )
        elif kind == "document":
            qs = qs.filter(Q(title__icontains=q) | Q(description__icontains=q))
        for obj in qs[: limit // len(OBJECT_TYPES) + 1]:
            entry = {
                "type": kind,
                "type_label": meta["label"],
                "id": obj.pk,
                "title": _object_title(kind, obj),
                "url_name": meta["url"],
            }
            results.append(entry)
        if len(results) >= limit:
            break
    if getattr(subsystem, "industry_template", None) == "invest":
        from delayu.models_invest import InvestProject

        for project in InvestProject.objects.filter(subsystem=subsystem).filter(
            Q(code__icontains=q) | Q(name__icontains=q)
        )[:limit]:
            results.append(
                {
                    "type": "invest_project",
                    "type_label": "Инвестпроект",
                    "id": project.pk,
                    "title": f"{project.code} — {project.name}",
                    "url_name": "invest-projects",
                }
            )
    if getattr(subsystem, "industry_template", None) == "fuel":
        from delayu.models_fuel import FuelApplication
        from delayu.services.privacy import mask_value, user_may_view_pii

        allow = user_may_view_pii(user) if user else False
        for app in FuelApplication.objects.filter(subsystem=subsystem).filter(
            Q(number__icontains=q) | Q(plate__icontains=q)
        )[:limit]:
            plate = app.plate if allow else mask_value(app.plate, 1)
            results.append(
                {
                    "type": "fuel_application",
                    "type_label": "Заявка на пропуск",
                    "id": app.pk,
                    "title": f"{app.number} — {plate}",
                    "url_name": "fuel-operator-applications",
                }
            )
    if getattr(subsystem, "industry_template", None) == "service":
        from delayu.models_service import ServiceCustomer, ServiceObject

        for customer in ServiceCustomer.objects.filter(subsystem=subsystem).filter(
            Q(number__icontains=q) | Q(display_name__icontains=q) | Q(phone__icontains=q)
        )[:limit]:
            results.append(
                {
                    "type": "service_customer",
                    "type_label": "Заказчик",
                    "id": customer.pk,
                    "title": f"{customer.number} — {customer.display_name}",
                    "url_name": "service-customer",
                }
            )
        for site in ServiceObject.objects.filter(subsystem=subsystem).filter(
            Q(code__icontains=q) | Q(title__icontains=q) | Q(address__icontains=q)
        )[:limit]:
            results.append(
                {
                    "type": "service_object",
                    "type_label": "Объект",
                    "id": site.pk,
                    "title": f"{site.code} — {site.title}",
                    "url_name": "service-object",
                }
            )
    return results[:limit]


def _object_title(kind, obj) -> str:
    if kind == "case":
        return f"{obj.number} — {obj.title}"
    if kind == "task":
        return obj.title
    if kind == "correspondence":
        return f"{obj.reg_number} — {obj.subject}"
    if kind == "document":
        return obj.title or obj.description or str(obj.pk)
    return str(obj)

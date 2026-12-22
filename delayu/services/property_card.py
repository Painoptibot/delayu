"""Сводка по объекту реестра для шапки карточки: аренда, долг, перечень 378.2, приватизация, контроль, обращения.

Правовые режимы (перечень МСП, фонд многодетных, аварийность) карточка выводит сама из legal_states.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyObject

ZERO = Decimal(0)


def _badge(label: str, color: str, *, url: str = "", hint: str = "", code: str = "") -> dict:
    return {"label": label, "color": color, "url": url, "hint": hint, "code": code}


def _money(value: Decimal) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")


def badges(obj: PropertyObject, user, today: date | None = None) -> list[dict]:
    """Значки состояния объекта; разделы, к которым у пользователя нет доступа, не раскрываются."""
    from delayu.services.access import user_can

    today = today or timezone.localdate()
    result = []
    if user_can(user, "P03", "view"):
        from delayu.models_property_contracts import LeaseContract
        from delayu.services.property_debt import contract_balance

        contracts = list(LeaseContract.objects.filter(items__object=obj, status=LeaseContract.Status.ACTIVE)
                         .select_related("tenant").distinct())
        debt = ZERO
        for c in contracts:
            result.append(_badge(f"{c.get_kind_display()}: {c.tenant.name}", "primary", code="contract",
                                 url=reverse("property-contract-detail", args=[c.pk]),
                                 hint=f"Договор № {c.number}, действует по {c.date_to:%d.%m.%Y}" if c.date_to
                                 else f"Договор № {c.number}"))
            balance = contract_balance(c, today)
            debt += max(balance["debt"], ZERO) + max(balance.get("penalty_debt") or ZERO, ZERO)
        if not contracts and obj.in_treasury:
            result.append(_badge("Свободен", "secondary", code="vacant", hint="Нет действующего договора"))
        if debt > 0:
            result.append(_badge(f"Долг {_money(debt)} руб.", "danger", code="debt",
                                 url=reverse("property-debtors"), hint="Основной долг и пени по договорам на сегодня"))
    from delayu.models_property_special import TaxListEntry

    entry = (TaxListEntry.objects.filter(object=obj, source__year__gte=today.year)
             .select_related("source").order_by("-source__year").first())
    if entry:
        result.append(_badge(f"Перечень 378.2 на {entry.source.year}", "warning", code="taxlist",
                             url=reverse("property-taxlist") + f"?show={entry.source_id}",
                             hint=f"Строка {entry.row}; налог от кадастровой стоимости"))
    if user_can(user, "P14", "view"):
        from delayu.models_property_trades import AuctionLot, PrivatizationItem

        item = PrivatizationItem.objects.filter(object=obj, status__in=("planned", "in_progress", "offer_sent")).first()
        if item:
            result.append(_badge(f"Приватизация {item.year}", "warning", code="privatization",
                                 url=reverse("property-privatization-plan", args=[item.plan_id]),
                                 hint=item.get_status_display()))
        lot = AuctionLot.objects.filter(object=obj, status="open").select_related("auction").first()
        if lot:
            result.append(_badge(f"Торги № {lot.auction.number}", "warning", code="auction",
                                 url=reverse("property-auction-detail", args=[lot.auction_id])))
    if user_can(user, "P15", "view"):
        from delayu.models_property_control import ControlEvent, ControlViolation

        open_violations = ControlViolation.objects.filter(event__object=obj, status__in=("found", "prescribed")).count()
        if open_violations:
            event = ControlEvent.objects.filter(object=obj).order_by("-date_from").first()
            result.append(_badge(f"Нарушения: {open_violations}", "danger", code="violations",
                                 url=reverse("property-control-detail", args=[event.pk]) if event else ""))
        elif ControlEvent.objects.filter(object=obj, status__in=("planned", "in_progress")).exists():
            result.append(_badge("Проверка запланирована", "secondary", code="control"))
    if user_can(user, "P16", "view"):
        from delayu.models_property_requests import PropertyAppeal

        appeals = PropertyAppeal.objects.filter(object=obj, status__in=("registered", "in_work", "suspended")).count()
        if appeals:
            result.append(_badge(f"Обращения в работе: {appeals}", "secondary", code="appeals",
                                 url=reverse("property-appeals") + f"?filter=open&q={obj.reg_number}"))
    if (obj.cadastral_number and obj.status == PropertyObject.Status.ACTIVE
            and not obj.rights.filter(Q(date_to__isnull=True) | Q(date_to__gte=today)).exists()):
        result.append(_badge("Право не зарегистрировано", "warning", code="no_right",
                             hint="Нет действующей записи о праве — проверьте выписку ЕГРН"))
    return result


def timeline(obj: PropertyObject, user, limit: int = 12) -> list[dict]:
    """Хронология объекта: учёт, права, договоры, выписки, проверки, обращения — от новых к старым."""
    from delayu.services.access import user_can

    events = [{"date": obj.included_at, "title": "Включён в реестр", "icon": "ri-add-circle-line"}]
    if obj.excluded_at:
        events.append({"date": obj.excluded_at, "title": "Исключён из реестра", "icon": "ri-close-circle-line"})
    for r in obj.rights.select_related("holder"):
        events.append({"date": r.date_from, "title": f"{r.get_kind_display()}: {r.holder}", "icon": "ri-shield-user-line"})
        if r.date_to:
            events.append({"date": r.date_to, "title": f"Прекращено: {r.get_kind_display()}", "icon": "ri-shield-line"})
    for e in obj.extracts.order_by("-issued_at")[:3]:
        events.append({"date": e.issued_at, "title": f"Выписка из реестра № {e.number}", "icon": "ri-file-list-3-line"})
    if user_can(user, "P03", "view"):
        from delayu.services.property_contracts import contracts_for_object

        for c in contracts_for_object(obj).select_related("tenant")[:10]:
            url = reverse("property-contract-detail", args=[c.pk])
            if c.signed_at:
                events.append({"date": c.signed_at, "title": f"Договор № {c.number} с {c.tenant.name}",
                               "icon": "ri-file-paper-2-line", "url": url})
            if c.terminated_at:
                events.append({"date": c.terminated_at, "title": f"Договор № {c.number} прекращён",
                               "icon": "ri-file-forbid-line", "url": url})
    if user_can(user, "P15", "view"):
        from delayu.models_property_control import ControlEvent

        for e in ControlEvent.objects.filter(object=obj).order_by("-date_from")[:5]:
            events.append({"date": e.date_from, "title": f"{e.get_kind_display()} № {e.number}: {e.get_status_display().lower()}",
                           "icon": "ri-shield-check-line", "url": reverse("property-control-detail", args=[e.pk])})
    if user_can(user, "P16", "view"):
        from delayu.models_property_requests import PropertyAppeal

        for a in PropertyAppeal.objects.filter(object=obj).order_by("-received_at")[:5]:
            events.append({"date": a.received_at, "title": f"Обращение № {a.number}: {a.get_status_display().lower()}",
                           "icon": "ri-question-answer-line", "url": reverse("property-appeal-detail", args=[a.pk])})
    events = [e for e in events if e["date"]]
    for e in events:
        if hasattr(e["date"], "date") and callable(e["date"].date):
            e["date"] = timezone.localtime(e["date"]).date() if timezone.is_aware(e["date"]) else e["date"].date()
    events.sort(key=lambda e: e["date"], reverse=True)
    return events[:limit]

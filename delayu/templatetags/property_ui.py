"""Общие элементы интерфейса контура «Имущество»."""

from django import template
from django.utils.dateformat import format as date_format
from django.utils.html import format_html

from delayu.services.property_deadlines import badge

register = template.Library()


@register.filter
def money(value, digits=2):
    """Сумма по-русски: пробел между разрядами, запятая перед копейками."""
    if value in (None, ""):
        return "—"
    try:
        text = f"{float(value):,.{int(digits)}f}"
    except (TypeError, ValueError):
        return value
    return text.replace(",", "\u00a0").replace(".", ",")


@register.simple_tag
def deadline_badge(due, status=None, open_statuses=""):
    """Срок цветной плашкой: просрочено — красный, до 3 дней — жёлтый, в срок — зелёный.

    Если передан перечень открытых статусов, а запись уже закрыта, срок выводится без цвета.
    """
    if not due:
        return "—"
    text = date_format(due, "d.m.Y")
    if open_statuses and status not in open_statuses.split():
        return format_html('<span class="text-muted">{}</span>', text)
    info = badge(due)
    if info["days"] < 0:
        hint = f"Просрочено на {-info['days']} дн."
    elif info["days"] == 0:
        hint = "Срок сегодня"
    else:
        hint = f"Осталось {info['days']} дн."
    return format_html('<span class="badge bg-label-{} text-nowrap" data-deadline="{}" title="{}">{}</span>',
                       info["color"], info["level"], hint, text)

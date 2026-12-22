from django import template

register = template.Library()


@register.simple_tag
def url_replace(request, **kwargs):
    """Сохранить GET-параметры при смене page и др."""
    params = request.GET.copy()
    for key, value in kwargs.items():
        if value is None:
            params.pop(key, None)
        else:
            params[key] = str(value)
    encoded = params.urlencode()
    return encoded


@register.simple_tag
def pagination_plan(page_obj):
    """Номера вокруг текущей страницы, края списка и прыжок на 10 страниц."""
    current = page_obj.number
    last = page_obj.paginator.num_pages
    radius = 3
    leap = 10
    wanted = {1, last}
    start = max(1, current - radius)
    end = min(last, current + radius)
    wanted.update(range(start, end + 1))
    ordered = sorted(wanted)
    pages = []
    previous = 0
    for number in ordered:
        if previous and number > previous + 1:
            pages.append({"kind": "gap"})
        pages.append({"kind": "page", "number": number, "current": number == current})
        previous = number
    jumps = []
    back = current - leap
    forward = current + leap
    if back >= 1 and back not in wanted:
        jumps.append({"label": "−10", "number": back, "forward": False})
    if forward <= last and forward not in wanted:
        jumps.append({"label": "+10", "number": forward, "forward": True})
    return {"pages": pages, "jumps": jumps}

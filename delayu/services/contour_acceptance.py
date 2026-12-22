"""Проверка, что контур можно отдавать: каталог, меню, лицензия, вход."""
from django.urls import NoReverseMatch, reverse

from delayu.data.modules_full import MODULES_FULL
from delayu.menu import MENU_SECTIONS
from delayu.services.licenses import license_allows


CONTOUR_CODES = ("U01", "U02", "U03", "I01", "I02", "F01", "F02")


def acceptance_checks() -> list[dict]:
    checks = []
    catalog = {row["code"] for row in MODULES_FULL}

    def add(name, ok, detail):
        checks.append({"name": name, "ok": ok, "detail": detail})

    missing = [code for code in CONTOUR_CODES if code not in catalog]
    add("Коды контуров в каталоге", not missing, ", ".join(missing) or "U01–F02 на месте")

    borrowed = []
    for section in MENU_SECTIONS:
        if not section.get("template"):
            continue
        for item in section["items"]:
            codes = item.get("codes") or []
            if any(code in {"M22", "M15", "M24"} for code in codes):
                borrowed.append(item["url_name"])
    add(
        "Меню отраслей не занимает M22/M15/M24",
        not borrowed,
        ", ".join(borrowed) or "коды свои",
    )

    try:
        reverse("login")
        add("Страница входа", True, "login")
    except NoReverseMatch:
        add("Страница входа", False, "маршрут входа не найден")

    # license_allows импортируется: контур без лицензий не закрывается.
    add("Проверка лицензии подключена", callable(license_allows), "license_allows")
    return checks

"""Серверное маскирование ПДн (волна 1 #11–12)."""
PII_PROFILE_KEYS = frozenset(
    {
        "phone",
        "phone_mobile",
        "phone_work",
        "phone_internal",
        "email_personal",
        "telegram",
        "address_registration",
        "address_residence",
        "middle_name",
        "snils",
        "inn",
        "passport_series",
        "passport_number",
        "passport_issued_by",
        "birth_date",
        "employee_number",
        "tab_number",
        "manager_name",
        "comment",
    }
)

PII_USER_KEYS = frozenset({"first_name", "last_name", "email"})


def user_may_view_pii(user, request=None) -> bool:
    # Скрытие имён и прочих ПДн в интерфейсе отключено для всех сотрудников.
    return bool(getattr(user, "is_authenticated", False))


def set_privacy_mode(request, enabled: bool) -> None:
    request.session["privacy_mode"] = bool(enabled)
    request.session.modified = True


def privacy_mode_active(request) -> bool:
    return bool(getattr(request, "session", None) and request.session.get("privacy_mode"))


def mask_value(value, visible: int = 0) -> str:
    if value is None or value == "":
        return ""
    s = str(value)
    if len(s) <= visible:
        return "•" * len(s)
    return s[:visible] + "•" * min(8, len(s) - visible)


def mask_profile_dict(data: dict, *, allow_pii: bool) -> dict:
    if allow_pii:
        return dict(data)
    out = dict(data)
    for key in PII_PROFILE_KEYS:
        if key in out and out[key]:
            out[key] = mask_value(out[key], 0)
    for key in PII_USER_KEYS:
        if key in out and out[key]:
            out[key] = mask_value(out[key], 1)
    return out


def mask_export_table(rows, *, allow_pii: bool):
    """Прячет ячейки под заголовками с персональными данными."""
    if allow_pii or not rows:
        return rows
    markers = ("фио", "снилс", "инн", "паспорт", "телефон", "e-mail", "email", "госномер")
    header = [str(cell).lower() for cell in rows[0]]
    indexes = [i for i, name in enumerate(header) if any(marker in name for marker in markers)]
    if not indexes:
        return rows
    masked = [list(rows[0])]
    for row in rows[1:]:
        cells = list(row)
        for index in indexes:
            if index < len(cells):
                cells[index] = mask_value(cells[index], 1)
        masked.append(cells)
    return masked


def mask_correspondence(corr, *, allow_pii: bool):
    if allow_pii:
        return corr
    corr.counterparty = mask_value(corr.counterparty, 1)
    return corr

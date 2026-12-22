"""Поля личного кабинета: показ, обязательность и свои поля контура."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django import forms

from delayu.forms import BOOTSTRAP, SELECT, BootstrapFormMixin, DatePickerInput
from delayu.models_business import PROFILE_ATTRIBUTE_GROUPS, CabinetProfileField, UserProfile

_READY = False

READONLY_CODES = frozenset(
    {
        "username",
        "is_active",
        "last_login",
        "must_change_password",
        "two_factor_enabled",
    }
)

_TYPE_OF = {
    "email": CabinetProfileField.FieldType.EMAIL,
    "email_personal": CabinetProfileField.FieldType.EMAIL,
    "birth_date": CabinetProfileField.FieldType.DATE,
    "hire_date": CabinetProfileField.FieldType.DATE,
    "dismissal_date": CabinetProfileField.FieldType.DATE,
    "passport_issued_date": CabinetProfileField.FieldType.DATE,
    "gender": CabinetProfileField.FieldType.CHOICE,
    "employment_type": CabinetProfileField.FieldType.CHOICE,
    "timezone": CabinetProfileField.FieldType.CHOICE,
    "locale": CabinetProfileField.FieldType.CHOICE,
    "comment": CabinetProfileField.FieldType.TEXTAREA,
    "phone": CabinetProfileField.FieldType.PHONE,
    "phone_mobile": CabinetProfileField.FieldType.PHONE,
    "phone_work": CabinetProfileField.FieldType.PHONE,
    "phone_internal": CabinetProfileField.FieldType.PHONE,
}

USER_FIELDS = ("first_name", "last_name", "email")
PROFILE_FIELDS = (
    "middle_name",
    "phone",
    "phone_mobile",
    "phone_work",
    "phone_internal",
    "email_personal",
    "telegram",
    "telegram_chat_id",
    "position_title",
    "employee_number",
    "department_text",
    "manager_name",
    "gender",
    "birth_date",
    "hire_date",
    "dismissal_date",
    "snils",
    "inn",
    "passport_series",
    "passport_number",
    "passport_issued_by",
    "passport_issued_date",
    "address_registration",
    "address_residence",
    "tab_number",
    "employment_type",
    "timezone",
    "locale",
    "comment",
)


def user_configures_cabinet(user, membership) -> bool:
    if not user.is_authenticated or membership is None:
        return False
    from delayu.services.scope import is_platform_admin

    if is_platform_admin(user):
        return True
    role = membership.role
    code = (getattr(role, "code", "") or "").lower()
    return bool(getattr(role, "is_subsystem_admin", False)) or code in {
        "admin",
        "uzhv_admin",
    } or code.endswith("_admin")


def ensure_cabinet_field_storage() -> None:
    global _READY
    if _READY:
        return
    from django.db import connection

    tables = set(connection.introspection.table_names())
    field_table = CabinetProfileField._meta.db_table
    if field_table not in tables:
        with connection.schema_editor() as editor:
            editor.create_model(CabinetProfileField)
    with connection.cursor() as cursor:
        field_columns = {col.name for col in connection.introspection.get_table_description(cursor, field_table)}
        if "is_removed" not in field_columns:
            cursor.execute(
                f"ALTER TABLE {field_table} ADD COLUMN is_removed boolean NOT NULL DEFAULT false"
            )
    table = UserProfile._meta.db_table
    with connection.cursor() as cursor:
        existing = {col.name for col in connection.introspection.get_table_description(cursor, table)}
        if "cabinet_extra" not in existing:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN cabinet_extra jsonb NOT NULL DEFAULT '{{}}'::jsonb"
            )
    _READY = True


def seed_cabinet_fields(subsystem) -> None:
    """Встроенные поля появляются один раз. Позже администратор правит их сам."""
    ensure_cabinet_field_storage()
    order = 0
    for group in PROFILE_ATTRIBUTE_GROUPS:
        for code, label in group["fields"]:
            if code in READONLY_CODES:
                continue
            order += 10
            CabinetProfileField.objects.get_or_create(
                subsystem=subsystem,
                code=code,
                defaults={
                    "label": label,
                    "group_title": group["title"],
                    "field_type": _TYPE_OF.get(code, CabinetProfileField.FieldType.TEXT),
                    "is_builtin": True,
                    "is_visible": True,
                    "is_required": False,
                    "sort_order": order,
                },
            )


def removed_cabinet_fields(subsystem):
    ensure_cabinet_field_storage()
    return CabinetProfileField.objects.filter(subsystem=subsystem, is_removed=True)


def restore_cabinet_field(row) -> None:
    row.is_removed = False
    row.is_visible = True
    row.save(update_fields=["is_removed", "is_visible", "updated_at"])


def copy_cabinet_fields(source, target) -> int:
    copied = 0
    for row in CabinetProfileField.objects.filter(subsystem=source, is_removed=False):
        _, created = CabinetProfileField.objects.get_or_create(
            subsystem=target,
            code=row.code,
            defaults={
                "label": row.label,
                "group_title": row.group_title,
                "field_type": row.field_type,
                "is_builtin": row.is_builtin,
                "is_visible": row.is_visible,
                "is_required": row.is_required,
                "choices": row.choices,
                "sort_order": row.sort_order,
            },
        )
        copied += int(created)
    return copied


def _profile_value(user, profile, code: str):
    if code in USER_FIELDS:
        return getattr(user, code, "")
    if code in PROFILE_FIELDS:
        return getattr(profile, code, "")
    return (profile.cabinet_extra or {}).get(code, "")


def incomplete_cabinet_staff(subsystem):
    from delayu.models import SubsystemMembership

    required = list(cabinet_rows(subsystem).filter(is_visible=True, is_required=True))
    if not required:
        return []
    rows = []
    memberships = SubsystemMembership.objects.filter(
        subsystem=subsystem, user__is_active=True
    ).select_related("user")
    for membership in memberships:
        profile, _ = UserProfile.objects.get_or_create(user=membership.user)
        missing = []
        for field in required:
            value = _profile_value(membership.user, profile, field.code)
            if value in (None, "", False):
                missing.append(field.label)
        if missing:
            rows.append({"user": membership.user, "missing": missing})
    return rows


def search_cabinet_staff(subsystem, query: str):
    from delayu.models import SubsystemMembership

    needle = (query or "").strip().lower()
    if len(needle) < 2:
        return []
    found = []
    memberships = SubsystemMembership.objects.filter(subsystem=subsystem).select_related("user")
    for membership in memberships:
        profile = UserProfile.objects.filter(user=membership.user).first()
        parts = [
            membership.user.get_full_name(),
            membership.user.username,
            membership.user.email,
        ]
        if profile is not None:
            parts.append(profile.position_title)
            parts.append(profile.phone)
            parts.append(profile.employee_number)
            parts.extend(str(value) for value in (profile.cabinet_extra or {}).values())
        if needle in " ".join(parts).lower():
            found.append(membership.user)
        if len(found) >= 30:
            break
    return found


def cabinet_rows(subsystem, *, include_removed=False):
    ensure_cabinet_field_storage()
    seed_cabinet_fields(subsystem)
    rows = CabinetProfileField.objects.filter(subsystem=subsystem)
    if not include_removed:
        rows = rows.filter(is_removed=False)
    return rows


def next_field_code(subsystem, label: str) -> str:
    from django.utils.text import slugify

    base = slugify(label)[:40]
    if not base:
        number = CabinetProfileField.objects.filter(subsystem=subsystem, code__startswith="extra-").count() + 1
        base = f"extra-{number}"
    code = base
    number = 2
    while CabinetProfileField.objects.filter(subsystem=subsystem, code=code).exists():
        code = f"{base}-{number}"
        number += 1
    return code


class CabinetFieldConfigForm(BootstrapFormMixin, forms.Form):
    label = forms.CharField(label="Название", max_length=255)
    group_title = forms.CharField(label="Группа", max_length=120, required=False)
    field_type = forms.ChoiceField(label="Тип", choices=CabinetProfileField.FieldType.choices)
    is_visible = forms.BooleanField(label="Показывать для заполнения", required=False, initial=True)
    is_required = forms.BooleanField(label="Обязательное", required=False)
    choices = forms.CharField(
        label="Варианты списка",
        required=False,
        widget=forms.Textarea(attrs={"class": BOOTSTRAP, "rows": 4}),
        help_text="Каждый вариант с новой строки. Нужно только для типа «Список».",
    )
    sort_order = forms.IntegerField(label="Порядок", min_value=0, max_value=9999, initial=100)

    def __init__(self, *args, builtin=False, **kwargs):
        self.builtin = builtin
        super().__init__(*args, **kwargs)
        if builtin:
            self.fields["field_type"].disabled = True

    def clean(self):
        data = super().clean()
        kind = data.get("field_type") or self.initial.get("field_type")
        if kind == CabinetProfileField.FieldType.CHOICE and not self.builtin:
            lines = [line.strip() for line in (data.get("choices") or "").splitlines() if line.strip()]
            if not lines:
                self.add_error("choices", "Укажите хотя бы один вариант.")
            else:
                data["choices"] = "\n".join(lines)
        if not data.get("is_visible"):
            data["is_required"] = False
        return data


def _choice_lines(raw: str) -> list[str]:
    return [line.strip() for line in (raw or "").splitlines() if line.strip()]


def _custom_field(row: CabinetProfileField, current):
    label = row.label + (" *" if row.is_required else "")
    required = row.is_required
    common = {"label": label, "required": required}
    kind = row.field_type
    if kind == CabinetProfileField.FieldType.TEXTAREA:
        field = forms.CharField(widget=forms.Textarea(attrs={"class": BOOTSTRAP, "rows": 2}), **common)
    elif kind == CabinetProfileField.FieldType.NUMBER:
        field = forms.DecimalField(max_digits=12, decimal_places=2, **common)
    elif kind == CabinetProfileField.FieldType.DATE:
        field = forms.DateField(widget=DatePickerInput(), **common)
    elif kind == CabinetProfileField.FieldType.EMAIL:
        field = forms.EmailField(**common)
    elif kind == CabinetProfileField.FieldType.PHONE:
        field = forms.CharField(max_length=32, widget=forms.TextInput(attrs={"class": BOOTSTRAP, "type": "tel"}), **common)
    elif kind == CabinetProfileField.FieldType.CHOICE:
        options = [(line, line) for line in _choice_lines(row.choices)]
        if not required:
            options = [("", "—")] + options
        field = forms.ChoiceField(choices=options, widget=forms.Select(attrs={"class": SELECT}), **common)
    elif kind == CabinetProfileField.FieldType.CHECKBOX:
        field = forms.BooleanField(
            required=required,
            label=label,
            widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        )
    else:
        field = forms.CharField(max_length=500, **common)
    if not isinstance(field.widget, (forms.CheckboxInput, forms.Select)) and "class" not in field.widget.attrs:
        field.widget.attrs["class"] = BOOTSTRAP
    field.widget.attrs["data-pii"] = "1"
    if current not in (None, ""):
        if kind == CabinetProfileField.FieldType.CHECKBOX:
            field.initial = str(current) in {"1", "true", "True", "on"}
        elif kind == CabinetProfileField.FieldType.DATE and isinstance(current, str):
            try:
                field.initial = date.fromisoformat(current[:10])
            except ValueError:
                field.initial = None
        else:
            field.initial = current
    return field


def bind_cabinet_fields(form, subsystem, profile) -> None:
    if subsystem is None:
        return
    rows = list(cabinet_rows(subsystem, include_removed=True))
    by_code = {row.code: row for row in rows}
    for name in list(form.fields):
        row = by_code.get(name)
        if row is None:
            continue
        if row.is_removed or not row.is_visible:
            form.fields.pop(name, None)
            continue
        form.fields[name].label = row.label + (" *" if row.is_required else "")
        form.fields[name].required = row.is_required
    if profile is None or form.is_bound:
        extra = {}
    else:
        extra = profile.cabinet_extra or {}
    for row in rows:
        if row.is_builtin or row.is_removed or not row.is_visible or row.code in form.fields:
            continue
        form.fields[row.code] = _custom_field(row, extra.get(row.code))


def apply_profile_save(form, user, profile):
    updates = []
    for attr in USER_FIELDS:
        if attr in form.fields:
            setattr(user, attr, form.cleaned_data.get(attr) or "")
            updates.append(attr)
    if updates:
        user.save(update_fields=updates)
    for field in PROFILE_FIELDS:
        if field not in form.fields:
            continue
        val = form.cleaned_data.get(field)
        if val is None:
            continue
        if val == "" and field.endswith("_date"):
            setattr(profile, field, None)
        else:
            setattr(profile, field, val)
    extra = dict(profile.cabinet_extra or {})
    known = set(USER_FIELDS) | set(PROFILE_FIELDS)
    for code in form.fields:
        if code in known:
            continue
        val = form.cleaned_data.get(code)
        if isinstance(val, date):
            val = val.isoformat()
        elif isinstance(val, bool):
            val = "1" if val else ""
        elif isinstance(val, Decimal):
            val = format(val, "f")
        elif val is None:
            val = ""
        extra[code] = val
    profile.cabinet_extra = extra
    profile.save()
    return profile


def profile_groups(form, user, profile, subsystem) -> list[dict]:
    from django.utils import timezone

    readonly = {
        "username": ("Логин", user.username),
        "is_active": ("Активен", "Да" if user.is_active else "Нет"),
        "last_login": (
            "Последний вход",
            timezone.localtime(user.last_login).strftime("%d.%m.%Y %H:%M") if user.last_login else "—",
        ),
        "must_change_password": ("Смена пароля", "Да" if profile.must_change_password else "Нет"),
        "two_factor_enabled": ("2FA", "Да" if profile.two_factor_enabled else "Нет"),
    }
    readonly_group = {
        "username": "Учётная запись",
        "is_active": "Учётная запись",
        "last_login": "Учётная запись",
        "must_change_password": "Система и безопасность",
        "two_factor_enabled": "Система и безопасность",
    }
    buckets: dict[str, list] = {}
    order: list[str] = []

    def bucket(title: str) -> list:
        if title not in buckets:
            buckets[title] = []
            order.append(title)
        return buckets[title]

    for code, (label, value) in readonly.items():
        bucket(readonly_group[code]).append({"label": label, "value": value, "readonly": True})
    if subsystem is not None:
        for row in cabinet_rows(subsystem):
            if not row.is_visible or row.code not in form.fields:
                continue
            bucket(row.group_title or "Профиль").append({"field": form[row.code]})
    return [{"title": title, "items": buckets[title]} for title in order if buckets[title]]

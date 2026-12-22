"""Письмо о регистрации сотрудника по шаблону M78."""
from __future__ import annotations

import os

from django.conf import settings
from django.db import transaction

from delayu.models import NotificationTemplate

EVENT_CODE = "staff_registered"

SECTION_PHRASES = {
    "uzhv_queue_spec": "малоимущие граждане и жилищная очередь, включая специальные категории",
    "uzhv_social_spec": "малоимущие и жилищная очередь, молодые семьи, дети-сироты",
    "uzhv_orphan_spec": "дети-сироты",
    "uzhv_hire_spec": "договоры найма и муниципальный жилищный фонд",
    "uzhv_inspector": "жилищный контроль и надзор",
    "uzhv_resettle_spec": "переселение из аварийного фонда и непригодные помещения",
    "uzhv_hire_resettle_spec": (
        "договоры найма, муниципальный жилищный фонд и переселение из аварийного фонда"
    ),
    "uzhv_office_spec": "обращения и отчётность",
}

EMAIL_BODY = (
    "Здравствуйте, {greeting}!\n\n"
    "Для вас создана учётная запись в {product}.\n\n"
    "Адрес системы: {link}\n"
    "Логин: {login}\n"
    "Пароль: {password}\n\n"
    "Доступные разделы: {sections}.\n\n"
    "После первого входа пароль лучше сменить в личном кабинете.\n\n"
    "Управление по жилищным вопросам"
)


def ensure_staff_registration_template(subsystem) -> NotificationTemplate:
    """Шаблон письма о регистрации. Уже изменённый текст не перезаписывается."""
    product = "АИС УЖВ «ДелаЮ»" if subsystem.code == "uzhv" else subsystem.name
    subject = "Регистрация в АИС УЖВ" if subsystem.code == "uzhv" else "Регистрация в {product}"
    template, _created = NotificationTemplate.objects.get_or_create(
        subsystem=subsystem,
        event_code=EVENT_CODE,
        channel=NotificationTemplate.Channel.EMAIL,
        defaults={
            "subject": subject,
            "body": EMAIL_BODY.replace("{product}", product) if subsystem.code == "uzhv" else EMAIL_BODY,
            "is_active": True,
        },
    )
    return template


def sections_for_role(role) -> str:
    code = getattr(role, "code", "") or ""
    phrase = SECTION_PHRASES.get(code)
    if phrase:
        return phrase
    from delayu.services.uzhv_roles import ROLE_SPECS

    spec = ROLE_SPECS.get(code) or {}
    return spec.get("label") or getattr(role, "name", "") or "разделы вашей роли"


def portal_url() -> str:
    portal = (os.environ.get("DELAYU_STAFF_PORTAL_URL") or "").strip().rstrip("/")
    if portal:
        return portal + "/"
    public = (getattr(settings, "DELAYU_PUBLIC_SITE_URL", "") or "").strip().rstrip("/")
    if public and "delau.tech" not in public:
        return public + "/"
    return ""


def notify_staff_registered(user, *, password: str, sections: str = "") -> bool:
    """Отправить письмо по шаблону staff_registered. Без адреса получателя ничего не шлёт."""
    from delayu.services.notify_dispatch import dispatch_event

    email = (user.email or "").strip()
    if not email or not password:
        return False
    membership = (
        user.subsystem_memberships.filter(is_default=True).select_related("subsystem", "role").first()
        or user.subsystem_memberships.select_related("subsystem", "role").first()
    )
    if membership is None:
        return False
    subsystem = membership.subsystem
    ensure_staff_registration_template(subsystem)
    profile = getattr(user, "delayu_profile", None)
    first = (user.first_name or "").strip()
    middle = (getattr(profile, "middle_name", "") or "").strip()
    greeting = " ".join(part for part in (first, middle) if part) or user.get_full_name() or user.username
    product = "АИС УЖВ «ДелаЮ»" if subsystem.code == "uzhv" else subsystem.name
    dispatch_event(
        subsystem,
        EVENT_CODE,
        [user],
        {
            "greeting": greeting,
            "product": product,
            "link": portal_url() or "адрес системы",
            "login": user.username,
            "password": password,
            "sections": sections or sections_for_role(membership.role),
        },
    )
    return True


def schedule_staff_registration(user, *, password: str, sections: str = "") -> None:
    """Письмо уходит после сохранения учётки, ошибка почты учётку не отменяет."""
    user_id = user.pk
    plain = password
    section_text = sections

    def _send():
        import logging

        from django.contrib.auth import get_user_model

        try:
            account = get_user_model().objects.filter(pk=user_id).first()
            if account is not None:
                notify_staff_registered(account, password=plain, sections=section_text)
        except Exception:
            logging.getLogger("delayu.mail").exception("staff registration mail failed")

    transaction.on_commit(_send)

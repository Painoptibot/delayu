"""Пользователь только для контура ДМС. Пароль берётся из окружения и не печатается."""

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Organization, Role, Subsystem, SubsystemMembership
from delayu.models_business import UserProfile

User = get_user_model()

USERNAME = "dms"
SUBSYSTEM_CODE = "property-krd"
ROLE_CODE = "prop_admin"
ORG_CODE = "dmsigz"


class Command(BaseCommand):
    help = "Создаёт или обновляет пользователя dms только в контуре ДМС"

    def handle(self, *args, **options):
        password = (os.environ.get("DMS_USER_PASSWORD") or "").strip()
        if not password:
            raise CommandError("Не задан пароль пользователя ДМС")

        subsystem = Subsystem.objects.filter(code=SUBSYSTEM_CODE, industry_template="property").first()
        if subsystem is None:
            raise CommandError("Контур ДМС не найден")
        organization = Organization.objects.filter(subsystem=subsystem, code=ORG_CODE).first()
        role = Role.objects.filter(subsystem=subsystem, code=ROLE_CODE).first()
        if organization is None or role is None:
            raise CommandError("В контуре ДМС нет организации или роли администратора")

        user, created = User.objects.get_or_create(
            username=USERNAME,
            defaults={
                "first_name": "ДМС",
                "last_name": "",
                "email": "",
                "is_active": True,
                "is_staff": False,
                "is_superuser": False,
            },
        )
        user.first_name = "ДМС"
        user.is_active = True
        user.is_staff = False
        user.is_superuser = False
        user.set_password(password)
        user.save()

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.active_subsystem = subsystem
        profile.save(update_fields=["active_subsystem", "updated_at"])

        SubsystemMembership.objects.filter(user=user).exclude(subsystem=subsystem).delete()
        membership, _ = SubsystemMembership.objects.update_or_create(
            user=user,
            subsystem=subsystem,
            defaults={
                "organization": organization,
                "role": role,
                "is_default": True,
            },
        )
        if not membership.is_default:
            membership.is_default = True
            membership.save(update_fields=["is_default"])

        state = "создан" if created else "обновлён"
        self.stdout.write(self.style.SUCCESS(f"Пользователь {USERNAME} {state}: только контур ДМС"))

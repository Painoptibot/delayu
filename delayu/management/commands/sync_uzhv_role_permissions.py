"""Пересчитать RoleModulePermission для ролей АИС УЖВ по матрице uzhv_roles."""
from django.core.management.base import BaseCommand

from delayu.models import ModuleCatalog, Role, RoleModulePermission, Subsystem, SubsystemModule
from delayu.services.scope import UZHV_MODULE_CODES
from delayu.services.uzhv_roles import ROLE_SPECS, perm_for_role


class Command(BaseCommand):
    help = "Обновить права ролей подсистемы УЖВ (после изменения uzhv_roles.py)"

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if not subsystem:
            self.stderr.write("Подсистема uzhv не найдена. Сначала: python manage.py seed_uzhv")
            return
        enabled = set(UZHV_MODULE_CODES)
        for mod in ModuleCatalog.objects.filter(code__in=enabled):
            SubsystemModule.objects.update_or_create(
                subsystem=subsystem,
                module=mod,
                defaults={"enabled": True},
            )
        for code, spec in ROLE_SPECS.items():
            Role.objects.update_or_create(
                subsystem=subsystem,
                code=code,
                defaults={"name": spec["label"], "is_system": bool(spec.get("system"))},
            )
        roles = Role.objects.filter(subsystem=subsystem)
        modules = list(ModuleCatalog.objects.all())
        count = 0
        for role in roles:
            for mod in modules:
                RoleModulePermission.objects.update_or_create(
                    role=role,
                    module=mod,
                    defaults=perm_for_role(role.code, mod.code),
                )
                count += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"Обновлено {count} записей прав для {roles.count()} ролей (подсистема {subsystem.code})"
            )
        )

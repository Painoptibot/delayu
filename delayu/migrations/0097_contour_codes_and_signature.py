"""Каталог контуров, права с прежних кодов и локальная подпись для уже существующих контуров."""
from django.db import migrations


CONTOUR_MODULES = [
    ("U01", "Учёт жилищных вопросов", "cases", 101),
    ("U02", "Обращения УЖВ", "docs", 102),
    ("U03", "Отчёты УЖВ", "analytics", 103),
    ("I01", "Инвестконтур", "cases", 111),
    ("I02", "Аналитика инвестиций", "analytics", 112),
    ("F01", "Топливный пропуск", "cases", 121),
    ("F02", "Аналитика пропуска", "analytics", 122),
]

TEMPLATE_CODES = {
    "uzhv": (("U01", "M22"), ("U02", "M24"), ("U03", "M15")),
    "invest": (("I01", "M22"), ("I02", "M15")),
    "fuel": (("F01", "M22"), ("F02", "M15")),
}

PERM_FIELDS = (
    "can_view",
    "can_create",
    "can_change",
    "can_delete",
    "can_view_pii",
    "can_export_pii",
    "can_approve",
    "can_sign",
    "can_archive",
    "can_bulk",
)


def forwards(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    Subsystem = apps.get_model("delayu", "Subsystem")
    SubsystemModule = apps.get_model("delayu", "SubsystemModule")
    Role = apps.get_model("delayu", "Role")
    RoleModulePermission = apps.get_model("delayu", "RoleModulePermission")
    SignaturePolicy = apps.get_model("delayu", "SignaturePolicy")

    catalog = {}
    for code, name, group, sort_order in CONTOUR_MODULES:
        module, _created = ModuleCatalog.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "group": group,
                "is_core": False,
                "sort_order": sort_order,
                "is_active": True,
            },
        )
        catalog[code] = module

    for subsystem in Subsystem.objects.all():
        pairs = TEMPLATE_CODES.get(subsystem.industry_template, ())
        for new_code, legacy_code in pairs:
            module = catalog[new_code]
            SubsystemModule.objects.get_or_create(
                subsystem=subsystem, module=module, defaults={"enabled": True}
            )
            legacy = ModuleCatalog.objects.filter(code=legacy_code).first()
            if not legacy:
                continue
            for role in Role.objects.filter(subsystem=subsystem):
                old = RoleModulePermission.objects.filter(role=role, module=legacy).first()
                if not old:
                    continue
                if RoleModulePermission.objects.filter(role=role, module=module).exists():
                    continue
                RoleModulePermission.objects.create(
                    role=role,
                    module=module,
                    **{field: getattr(old, field) for field in PERM_FIELDS},
                )
        SignaturePolicy.objects.get_or_create(subsystem=subsystem, defaults={"mode": "local"})


def backwards(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    SignaturePolicy = apps.get_model("delayu", "SignaturePolicy")
    SignaturePolicy.objects.all().delete()
    ModuleCatalog.objects.filter(code__in=[row[0] for row in CONTOUR_MODULES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0096_contour_delivery"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]

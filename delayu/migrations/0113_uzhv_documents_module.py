from django.db import migrations


def add_u05(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    ModuleCatalog.objects.update_or_create(
        code="U05",
        defaults={
            "name": "Документы УЖВ",
            "description": "Постановления и решения из АИС МПА: реквизиты, файлы и привязки.",
            "group": "docs",
            "is_core": False,
            "sort_order": 105,
            "is_active": True,
        },
    )


def remove_u05(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    ModuleCatalog.objects.filter(code="U05").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0112_uzhv_mpa_document_file"),
    ]

    operations = [
        migrations.RunPython(add_u05, remove_u05),
    ]

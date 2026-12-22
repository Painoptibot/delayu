"""Контур «АИС Имущество»: шаблон подсистемы и коды модулей P01–P12."""
from django.db import migrations, models

PROPERTY_MODULES = [
    ("P01", "Реестр имущества", "cases", 131),
    ("P02", "Субъекты и права", "cases", 132),
    ("P03", "Договоры", "cases", 133),
    ("P04", "Начисления", "cases", 134),
    ("P05", "Платежи и расчёты", "cases", 135),
    ("P06", "Претензии и иски", "cases", 136),
    ("P07", "Документы и СЭД", "docs", 137),
    ("P08", "Кабинет балансодержателя", "cases", 138),
    ("P09", "Отчёты и формы", "analytics", 139),
    ("P10", "Внешние интеграции", "cases", 140),
    ("P11", "Перенос данных", "cases", 141),
    ("P12", "Настройки контура", "cases", 142),
]


def forwards(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    for code, name, group, sort_order in PROPERTY_MODULES:
        ModuleCatalog.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "group": group,
                "is_core": False,
                "sort_order": sort_order,
                "is_active": True,
            },
        )


def backwards(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    ModuleCatalog.objects.filter(code__in=[row[0] for row in PROPERTY_MODULES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0130_mind_node_folded"),
    ]

    operations = [
        migrations.AlterField(
            model_name="subsystem",
            name="industry_template",
            field=models.CharField(
                choices=[
                    ("generic", "Универсальная"),
                    ("municipal", "Муниципалитет"),
                    ("agency", "Ведомство"),
                    ("holding", "Холдинг"),
                    ("uzhv", "АИС УЖВ"),
                    ("fuel", "Топливный пропуск"),
                    ("invest", "Инвестконтур"),
                    ("service", "Сервисный контур"),
                    ("property", "АИС Имущество"),
                    ("arch", "Архитектура края"),
                ],
                default="generic",
                max_length=32,
                verbose_name="Шаблон отрасли",
            ),
        ),
        migrations.RunPython(forwards, backwards),
    ]

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def add_module(apps, schema_editor):
    ModuleCatalog = apps.get_model("delayu", "ModuleCatalog")
    ModuleCatalog.objects.get_or_create(
        code="P21",
        defaults={
            "name": "Складской учёт",
            "group": "cases",
            "is_core": False,
            "sort_order": 151,
            "is_active": True,
        },
    )


def remove_module(apps, schema_editor):
    apps.get_model("delayu", "ModuleCatalog").objects.filter(code="P21").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0152_property_geo_zones"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PropertyStockItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=32, verbose_name="Код")),
                ("name", models.CharField(max_length=255, verbose_name="Наименование")),
                ("unit", models.CharField(default="шт", max_length=32, verbose_name="Единица")),
                ("category", models.CharField(choices=[("material", "Материальные запасы"), ("movable", "Движимое имущество")], default="material", max_length=16, verbose_name="Категория")),
                ("is_active", models.BooleanField(default=True, verbose_name="Действует")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="delayu.subsystem")),
            ],
            options={
                "verbose_name": "Номенклатура склада",
                "verbose_name_plural": "Номенклатура склада",
                "ordering": ("name",),
            },
        ),
        migrations.CreateModel(
            name="PropertyWarehouse",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=32, verbose_name="Код")),
                ("name", models.CharField(max_length=255, verbose_name="Наименование")),
                ("kind", models.CharField(choices=[("treasury", "Склад казны"), ("holder", "Склад балансодержателя")], default="holder", max_length=16, verbose_name="Вид")),
                ("address", models.CharField(blank=True, max_length=512, verbose_name="Адрес")),
                ("is_active", models.BooleanField(default=True, verbose_name="Действует")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("holder", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="delayu.propertysubject", verbose_name="Балансодержатель")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="delayu.subsystem")),
            ],
            options={
                "verbose_name": "Склад",
                "verbose_name_plural": "Склады",
                "ordering": ("name",),
            },
        ),
        migrations.CreateModel(
            name="PropertyStockDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=32, verbose_name="Номер")),
                ("kind", models.CharField(choices=[("receipt", "Поступление"), ("issue", "Отпуск"), ("transfer", "Перемещение"), ("writeoff", "Списание"), ("inventory", "Инвентаризация")], max_length=16, verbose_name="Вид")),
                ("status", models.CharField(choices=[("draft", "Черновик"), ("posted", "Проведён")], default="draft", max_length=16, verbose_name="Статус")),
                ("date", models.DateField(verbose_name="Дата")),
                ("basis", models.CharField(blank=True, max_length=255, verbose_name="Документ-основание")),
                ("note", models.CharField(blank=True, max_length=512, verbose_name="Примечание")),
                ("posted_at", models.DateTimeField(blank=True, null=True, verbose_name="Проведён")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL, verbose_name="Автор")),
                ("posted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL, verbose_name="Провёл")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="delayu.subsystem")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="documents", to="delayu.propertywarehouse", verbose_name="Склад")),
                ("warehouse_to", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="delayu.propertywarehouse", verbose_name="Склад-получатель")),
            ],
            options={
                "verbose_name": "Складской документ",
                "verbose_name_plural": "Складские документы",
                "ordering": ("-date", "-pk"),
            },
        ),
        migrations.CreateModel(
            name="PropertyStockLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("qty", models.DecimalField(decimal_places=3, max_digits=14, verbose_name="Количество")),
                ("price", models.DecimalField(decimal_places=2, default=0, max_digits=14, verbose_name="Цена")),
                ("movement", models.DecimalField(blank=True, decimal_places=3, help_text="Знаковое изменение остатка склада-источника. Заполняется при проведении.", max_digits=14, null=True, verbose_name="Движение")),
                ("amount", models.DecimalField(decimal_places=2, default=0, max_digits=16, verbose_name="Сумма")),
                ("document", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="delayu.propertystockdocument")),
                ("item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="delayu.propertystockitem", verbose_name="Номенклатура")),
            ],
            options={
                "verbose_name": "Строка складского документа",
                "verbose_name_plural": "Строки складского документа",
                "ordering": ("pk",),
            },
        ),
        migrations.AddConstraint(
            model_name="propertystockitem",
            constraint=models.UniqueConstraint(fields=("subsystem", "code"), name="prop_stock_item_code_uniq"),
        ),
        migrations.AddConstraint(
            model_name="propertystockline",
            constraint=models.UniqueConstraint(fields=("document", "item"), name="prop_stock_line_item_uniq"),
        ),
        migrations.AddConstraint(
            model_name="propertywarehouse",
            constraint=models.UniqueConstraint(fields=("subsystem", "code"), name="prop_warehouse_code_uniq"),
        ),
        migrations.AddConstraint(
            model_name="propertystockdocument",
            constraint=models.UniqueConstraint(fields=("subsystem", "number"), name="prop_stock_doc_number_uniq"),
        ),
        migrations.RunPython(add_module, remove_module),
    ]

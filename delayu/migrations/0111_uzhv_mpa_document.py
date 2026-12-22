from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0110_uzhv_building_address_unique"),
    ]

    operations = [
        migrations.CreateModel(
            name="UzhvMpaDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("act_kind", models.CharField(max_length=16, verbose_name="Вид")),
                ("act_number", models.CharField(max_length=32, verbose_name="Номер")),
                ("act_date", models.DateField(verbose_name="Дата")),
                ("mpa_isn", models.BigIntegerField(blank=True, null=True, verbose_name="ISN в МПА")),
                ("title", models.CharField(blank=True, max_length=500, verbose_name="Название")),
                ("file", models.FileField(blank=True, upload_to="uzhv/mpa/%Y/", verbose_name="Файл")),
                ("original_name", models.CharField(blank=True, max_length=255, verbose_name="Имя файла")),
                ("status", models.CharField(choices=[("found", "Найден"), ("missing", "Нет в МПА"), ("error", "Ошибка")], default="missing", max_length=16)),
                ("error_message", models.CharField(blank=True, max_length=500)),
                ("checked_at", models.DateTimeField(auto_now=True)),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="uzhv_mpa_documents", to="delayu.subsystem")),
            ],
            options={
                "verbose_name": "Документ АИС МПА",
                "verbose_name_plural": "Документы АИС МПА",
                "ordering": ["-act_date", "act_number"],
                "unique_together": {("subsystem", "act_kind", "act_number", "act_date")},
            },
        ),
    ]

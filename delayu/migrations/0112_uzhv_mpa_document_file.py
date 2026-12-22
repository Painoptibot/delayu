from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0111_uzhv_mpa_document"),
    ]

    operations = [
        migrations.AlterField(
            model_name="uzhvmpadocument",
            name="status",
            field=models.CharField(
                choices=[
                    ("found", "Найден"),
                    ("missing", "Нет в МПА"),
                    ("noted", "Уже было в контуре"),
                    ("error", "Ошибка"),
                ],
                default="missing",
                max_length=16,
            ),
        ),
        migrations.CreateModel(
            name="UzhvMpaDocumentFile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mpa_file_id", models.BigIntegerField(verbose_name="ISN файла в МПА")),
                ("original_name", models.CharField(blank=True, max_length=255, verbose_name="Имя файла")),
                ("file", models.FileField(upload_to="uzhv/mpa/%Y/", verbose_name="Файл")),
                (
                    "document",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="files",
                        to="delayu.uzhvmpadocument",
                    ),
                ),
            ],
            options={
                "verbose_name": "Файл АИС МПА",
                "verbose_name_plural": "Файлы АИС МПА",
                "unique_together": {("document", "mpa_file_id")},
            },
        ),
    ]

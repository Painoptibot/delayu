import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0122_merge_service_follow_and_contracts"),
    ]

    operations = [
        migrations.CreateModel(
            name="MindMap",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255, verbose_name="Карта")),
                ("note", models.TextField(blank=True, verbose_name="Заметка")),
                ("background", models.ImageField(blank=True, upload_to="mind-maps/", verbose_name="Фон листа")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "subsystem",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="mind_maps",
                        to="delayu.subsystem",
                    ),
                ),
            ],
            options={
                "verbose_name": "Карта задач",
                "verbose_name_plural": "Карты задач",
                "ordering": ["-updated_at"],
            },
        ),
        migrations.CreateModel(
            name="MindNode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255, verbose_name="Узел")),
                ("body", models.TextField(blank=True, verbose_name="Текст")),
                (
                    "shape",
                    models.CharField(
                        choices=[("branch", "Ветка"), ("note", "Заметка"), ("hub", "Узел")],
                        default="branch",
                        max_length=16,
                    ),
                ),
                ("color", models.CharField(default="blue", max_length=16)),
                ("x", models.IntegerField(default=40)),
                ("y", models.IntegerField(default=40)),
                (
                    "mind_map",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="nodes",
                        to="delayu.mindmap",
                    ),
                ),
                (
                    "parent",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="children",
                        to="delayu.mindnode",
                    ),
                ),
            ],
            options={
                "verbose_name": "Узел карты",
                "verbose_name_plural": "Узлы карты",
                "ordering": ["y", "x", "pk"],
            },
        ),
        migrations.CreateModel(
            name="MindBinding",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "kind",
                    models.CharField(
                        choices=[("task", "Задача Ганта"), ("module", "Модуль"), ("nsi", "Справочник")],
                        max_length=16,
                    ),
                ),
                ("module_code", models.CharField(blank=True, max_length=8)),
                ("label", models.CharField(blank=True, max_length=255)),
                (
                    "classifier",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="mind_bindings",
                        to="delayu.nsiclassifier",
                    ),
                ),
                (
                    "node",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="bindings",
                        to="delayu.mindnode",
                    ),
                ),
                (
                    "task",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="mind_bindings",
                        to="delayu.taskitem",
                    ),
                ),
            ],
            options={
                "verbose_name": "Привязка узла",
                "verbose_name_plural": "Привязки узлов",
            },
        ),
    ]

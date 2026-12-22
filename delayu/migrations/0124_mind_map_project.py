import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0123_mind_map"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindmap",
            name="due_on",
            field=models.DateField(blank=True, null=True, verbose_name="Срок"),
        ),
        migrations.AddField(
            model_name="mindmap",
            name="start_on",
            field=models.DateField(blank=True, null=True, verbose_name="Начало"),
        ),
        migrations.AddField(
            model_name="mindmap",
            name="status",
            field=models.CharField(
                choices=[("active", "В работе"), ("paused", "Пауза"), ("done", "Завершён")],
                default="active",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="due_on",
            field=models.DateField(blank=True, null=True, verbose_name="Срок"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="kind",
            field=models.CharField(
                choices=[
                    ("project", "Проект"),
                    ("task", "Задача"),
                    ("subtask", "Подзадача"),
                    ("milestone", "Контрольный срок"),
                    ("note", "Заметка"),
                ],
                default="task",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="priority",
            field=models.PositiveSmallIntegerField(default=2, verbose_name="Приоритет"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="progress",
            field=models.PositiveSmallIntegerField(default=0, verbose_name="Готовность"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="start_on",
            field=models.DateField(blank=True, null=True, verbose_name="Начало"),
        ),
        migrations.CreateModel(
            name="MindCheckpoint",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255, verbose_name="Точка")),
                ("due_on", models.DateField(verbose_name="Срок")),
                ("done", models.BooleanField(default=False, verbose_name="Отмечена")),
                (
                    "node",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="checkpoints",
                        to="delayu.mindnode",
                    ),
                ),
            ],
            options={
                "verbose_name": "Контрольный срок",
                "verbose_name_plural": "Контрольные сроки",
                "ordering": ["due_on", "pk"],
            },
        ),
        migrations.CreateModel(
            name="MindLink",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "kind",
                    models.CharField(
                        choices=[("relates", "Связана"), ("depends", "Зависит"), ("blocks", "Блокирует")],
                        default="depends",
                        max_length=16,
                    ),
                ),
                ("label", models.CharField(blank=True, max_length=128, verbose_name="Подпись")),
                (
                    "mind_map",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="links",
                        to="delayu.mindmap",
                    ),
                ),
                (
                    "source",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="links_out",
                        to="delayu.mindnode",
                    ),
                ),
                (
                    "target",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="links_in",
                        to="delayu.mindnode",
                    ),
                ),
            ],
            options={
                "verbose_name": "Связь задач",
                "verbose_name_plural": "Связи задач",
                "unique_together": {("source", "target", "kind")},
            },
        ),
    ]

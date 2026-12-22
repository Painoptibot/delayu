from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0127_mind_link_style"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindnode",
            name="effort_hours",
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="Время решения, ч"),
        ),
        migrations.AddField(
            model_name="taskitem",
            name="effort_hours",
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="Время решения, ч"),
        ),
        migrations.CreateModel(
            name="MindNodeLink",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("url", models.URLField(max_length=500, verbose_name="Ссылка")),
                ("label", models.CharField(blank=True, max_length=120, verbose_name="Подпись")),
                (
                    "node",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="urls",
                        to="delayu.mindnode",
                    ),
                ),
            ],
            options={
                "verbose_name": "Ссылка узла",
                "verbose_name_plural": "Ссылки узлов",
                "ordering": ["pk"],
            },
        ),
        migrations.CreateModel(
            name="MindNodeFile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("file", models.FileField(upload_to="mind-nodes/%Y/%m/", verbose_name="Файл")),
                ("name", models.CharField(max_length=120, verbose_name="Имя")),
                (
                    "node",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="files",
                        to="delayu.mindnode",
                    ),
                ),
            ],
            options={
                "verbose_name": "Файл узла",
                "verbose_name_plural": "Файлы узлов",
                "ordering": ["pk"],
            },
        ),
        migrations.CreateModel(
            name="TaskReference",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("url", models.URLField(max_length=500, verbose_name="Ссылка")),
                ("label", models.CharField(blank=True, max_length=120, verbose_name="Подпись")),
                (
                    "task",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="references",
                        to="delayu.taskitem",
                    ),
                ),
            ],
            options={
                "verbose_name": "Ссылка задачи",
                "verbose_name_plural": "Ссылки задач",
                "ordering": ["pk"],
            },
        ),
        migrations.CreateModel(
            name="TaskAttachment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("file", models.FileField(upload_to="task-files/%Y/%m/", verbose_name="Файл")),
                ("name", models.CharField(max_length=120, verbose_name="Имя")),
                (
                    "task",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="attachments",
                        to="delayu.taskitem",
                    ),
                ),
            ],
            options={
                "verbose_name": "Файл задачи",
                "verbose_name_plural": "Файлы задач",
                "ordering": ["pk"],
            },
        ),
    ]

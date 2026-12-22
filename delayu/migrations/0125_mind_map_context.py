from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0124_mind_map_project"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindnode",
            name="floating",
            field=models.BooleanField(default=False, verbose_name="Свободная тема"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="framed",
            field=models.BooleanField(default=False, verbose_name="Граница"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="tag",
            field=models.CharField(blank=True, max_length=64, verbose_name="Метка"),
        ),
        migrations.AlterField(
            model_name="mindnode",
            name="kind",
            field=models.CharField(
                choices=[
                    ("project", "Проект"),
                    ("task", "Задача"),
                    ("subtask", "Подзадача"),
                    ("milestone", "Контрольный срок"),
                    ("note", "Заметка"),
                    ("callout", "Выноска"),
                    ("summary", "Сводка"),
                ],
                default="task",
                max_length=16,
            ),
        ),
    ]

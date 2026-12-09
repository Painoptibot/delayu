import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0116_service_follow"),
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
                    ("arch", "Архитектура края"),
                ],
                default="generic",
                max_length=32,
                verbose_name="Шаблон отрасли",
            ),
        ),
        migrations.CreateModel(
            name="IrgigKrtContract",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=32, verbose_name="Номер")),
                ("title", models.CharField(max_length=255, verbose_name="Территория")),
                ("municipality", models.CharField(max_length=128, verbose_name="Муниципалитет")),
                ("holder", models.CharField(blank=True, max_length=255, verbose_name="Правообладатель")),
                ("stage", models.CharField(choices=[("intake", "Заявление и концепция"), ("note", "Аналитическая записка"), ("agencies", "Своды и ведомства"), ("wg", "Рабочая группа"), ("contract", "Договор"), ("dpt", "ДПТ"), ("addendum", "Доп. соглашение"), ("build", "Реализация")], max_length=16, verbose_name="Шаг")),
                ("risk", models.CharField(choices=[("ok", "В сроке"), ("soon", "Срок близко"), ("late", "Просрочка")], default="ok", max_length=8, verbose_name="Срок")),
                ("signed_on", models.DateField(blank=True, null=True, verbose_name="Дата договора")),
                ("term_label", models.CharField(blank=True, max_length=120, verbose_name="Подпись срока")),
                ("area_ha", models.DecimalField(decimal_places=1, default=0, max_digits=8, verbose_name="Площадь, га")),
                ("housing_m2", models.PositiveIntegerField(default=0, verbose_name="Жильё, м²")),
                ("residents", models.PositiveIntegerField(default=0, verbose_name="Жители")),
                ("green_ha", models.DecimalField(decimal_places=1, default=0, max_digits=8, verbose_name="Озеленение, га")),
                ("obligations", models.CharField(blank=True, max_length=255, verbose_name="Обязательства")),
                ("irgig_task", models.CharField(blank=True, max_length=255, verbose_name="Шаг института")),
                ("dept_note", models.CharField(blank=True, max_length=255, verbose_name="Что видно департаменту")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_krt_contracts", to="delayu.subsystem")),
            ],
            options={
                "verbose_name": "Договор КРТ",
                "verbose_name_plural": "Договоры КРТ",
                "ordering": ["number"],
                "unique_together": {("subsystem", "number")},
            },
        ),
    ]

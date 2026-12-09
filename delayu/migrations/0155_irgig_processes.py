import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0154_arch_contour"),
    ]

    operations = [
        migrations.CreateModel(
            name="IrgigPzzDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=32, verbose_name="Номер")),
                ("municipality", models.CharField(max_length=128, verbose_name="Муниципалитет")),
                ("title", models.CharField(max_length=255, verbose_name="Документ")),
                ("version", models.CharField(max_length=32, verbose_name="Версия")),
                ("status", models.CharField(choices=[("intake", "Приём комплекта"), ("flk", "ФЛК"), ("review", "Экспертиза"), ("remarks", "Замечания"), ("approved", "Утверждён")], max_length=16, verbose_name="Шаг")),
                ("vector_ok", models.BooleanField(default=False, verbose_name="Вектор")),
                ("raster_ok", models.BooleanField(default=False, verbose_name="Растр")),
                ("semantics_ok", models.BooleanField(default=False, verbose_name="Семантика")),
                ("review_label", models.CharField(blank=True, max_length=120, verbose_name="Пересмотр")),
                ("note", models.CharField(blank=True, max_length=255, verbose_name="Что проверяется")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_pzz", to="delayu.subsystem")),
            ],
            options={
                "verbose_name": "Документ ПЗЗ",
                "verbose_name_plural": "Документы ПЗЗ",
                "ordering": ["number"],
                "unique_together": {("subsystem", "number")},
            },
        ),
        migrations.CreateModel(
            name="IrgigNote",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=32, verbose_name="Дело")),
                ("title", models.CharField(max_length=255, verbose_name="Тема")),
                ("kind", models.CharField(choices=[("note", "Аналитическая записка"), ("svod", "Сводное заключение")], max_length=8, verbose_name="Вид")),
                ("status", models.CharField(choices=[("typical", "Типовые блоки"), ("case", "Данные дела"), ("norms", "Нормы"), ("ready", "Готово к выгрузке")], max_length=16, verbose_name="Шаг")),
                ("typical", models.CharField(blank=True, max_length=255, verbose_name="Типовые замечания")),
                ("individual", models.CharField(blank=True, max_length=255, verbose_name="По этому делу")),
                ("norms", models.CharField(blank=True, max_length=255, verbose_name="Нормы")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_notes", to="delayu.subsystem")),
            ],
            options={"verbose_name": "Записка или свод", "verbose_name_plural": "Записки и своды", "ordering": ["number", "kind"]},
        ),
        migrations.CreateModel(
            name="IrgigAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=32, verbose_name="Номер")),
                ("title", models.CharField(max_length=255, verbose_name="Тема")),
                ("source", models.CharField(max_length=128, verbose_name="Откуда")),
                ("due_label", models.CharField(max_length=80, verbose_name="Срок")),
                ("status", models.CharField(choices=[("new", "Входящее"), ("work", "Поручение в работе"), ("late", "Срок вышел"), ("done", "Исполнено")], max_length=16, verbose_name="Шаг")),
                ("owner", models.CharField(max_length=80, verbose_name="Кто ведёт")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_assignments", to="delayu.subsystem")),
            ],
            options={
                "verbose_name": "Поручение",
                "verbose_name_plural": "Поручения",
                "ordering": ["number"],
                "unique_together": {("subsystem", "number")},
            },
        ),
        migrations.CreateModel(
            name="IrgigAgencyRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("case_number", models.CharField(max_length=32, verbose_name="Дело")),
                ("agency", models.CharField(max_length=180, verbose_name="Кому")),
                ("lane", models.CharField(choices=[("dag", "Отдел ДАГ"), ("agency", "Краевое ведомство")], max_length=16, verbose_name="Контур")),
                ("term_days", models.PositiveSmallIntegerField(verbose_name="Срок, дни")),
                ("status", models.CharField(choices=[("sent", "Запрос отправлен"), ("wait", "Ждём ответ"), ("late", "Срок ответа вышел"), ("answered", "Позиция получена"), ("escalated", "Эскалация")], max_length=16, verbose_name="Шаг")),
                ("position", models.CharField(blank=True, max_length=255, verbose_name="Позиция")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_agencies", to="delayu.subsystem")),
            ],
            options={"verbose_name": "Запрос ведомству", "verbose_name_plural": "Запросы ведомствам", "ordering": ["case_number", "agency"]},
        ),
        migrations.CreateModel(
            name="IrgigMuniPackage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("municipality", models.CharField(max_length=128, verbose_name="Муниципалитет")),
                ("subject", models.CharField(max_length=255, verbose_name="Предмет")),
                ("kind", models.CharField(max_length=64, verbose_name="Вид")),
                ("status", models.CharField(choices=[("received", "Поступило"), ("check", "Проверка комплекта"), ("remarks", "Замечания муниципалитету"), ("accepted", "Принято")], max_length=16, verbose_name="Шаг")),
                ("completeness", models.CharField(max_length=255, verbose_name="Комплект")),
                ("remark", models.CharField(blank=True, max_length=255, verbose_name="Ответ муниципалитету")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_muni", to="delayu.subsystem")),
            ],
            options={"verbose_name": "Пакет муниципалитета", "verbose_name_plural": "Пакеты муниципалитетов", "ordering": ["municipality", "subject"]},
        ),
        migrations.CreateModel(
            name="IrgigChannelExchange",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("channel", models.CharField(choices=[("smev", "СМЭВ"), ("rgis", "РГИС"), ("gisogd", "ГИСОГД края")], max_length=16, verbose_name="Канал")),
                ("system_name", models.CharField(max_length=128, verbose_name="Система")),
                ("subject", models.CharField(max_length=255, verbose_name="Предмет")),
                ("related", models.CharField(blank=True, max_length=64, verbose_name="Дело")),
                ("status", models.CharField(choices=[("draft", "Черновик"), ("sent", "Отправлено"), ("received", "Ответ получен"), ("rejected", "Возврат")], max_length=16, verbose_name="Шаг")),
                ("request_note", models.CharField(max_length=255, verbose_name="Запрос")),
                ("response_note", models.CharField(blank=True, max_length=255, verbose_name="Ответ")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_exchanges", to="delayu.subsystem")),
            ],
            options={"verbose_name": "Обмен", "verbose_name_plural": "Обмены", "ordering": ["channel", "system_name"]},
        ),
    ]

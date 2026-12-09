import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0155_irgig_processes"),
    ]

    operations = [
        migrations.AddField(model_name="irgigkrtcontract", name="opened_on", field=models.DateField(blank=True, null=True, verbose_name="Старт 70 дней")),
        migrations.AddField(model_name="irgigkrtcontract", name="dpt_started_on", field=models.DateField(blank=True, null=True, verbose_name="Старт ДПТ")),
        migrations.AddField(model_name="irgigkrtcontract", name="lat", field=models.DecimalField(blank=True, decimal_places=5, max_digits=8, null=True, verbose_name="Широта")),
        migrations.AddField(model_name="irgigkrtcontract", name="lng", field=models.DecimalField(blank=True, decimal_places=5, max_digits=8, null=True, verbose_name="Долгота")),
        migrations.AddField(model_name="irgigkrtcontract", name="good_faith", field=models.CharField(blank=True, max_length=120, verbose_name="Добросовестность")),
        migrations.AddField(model_name="irgigkrtcontract", name="good_faith_source", field=models.CharField(blank=True, max_length=255, verbose_name="Источник отметки")),
        migrations.AddField(model_name="irgigkrtcontract", name="origin", field=models.CharField(default="sample", max_length=16, verbose_name="Происхождение цифр")),
        migrations.AddField(model_name="irgigpzzdocument", name="attributes_ok", field=models.BooleanField(default=False, verbose_name="Атрибуты")),
        migrations.AddField(model_name="irgigpzzdocument", name="changed_vector", field=models.BooleanField(default=False, verbose_name="В версии сменился вектор")),
        migrations.AddField(model_name="irgigpzzdocument", name="changed_raster", field=models.BooleanField(default=False, verbose_name="В версии сменился растр")),
        migrations.AddField(model_name="irgigpzzdocument", name="changed_semantics", field=models.BooleanField(default=False, verbose_name="В версии сменилась семантика")),
        migrations.AddField(model_name="irgigpzzdocument", name="rgis_status", field=models.CharField(blank=True, max_length=120, verbose_name="Публикация РГИС")),
        migrations.AddField(model_name="irgigpzzdocument", name="gml_ready", field=models.BooleanField(default=False, verbose_name="GML для ФГИС ТП")),
        migrations.AddField(model_name="irgigpzzdocument", name="nspd_note", field=models.CharField(blank=True, max_length=255, verbose_name="Сверка НСПД")),
        migrations.AddField(model_name="irgigpzzdocument", name="lat", field=models.DecimalField(blank=True, decimal_places=5, max_digits=8, null=True, verbose_name="Широта")),
        migrations.AddField(model_name="irgigpzzdocument", name="lng", field=models.DecimalField(blank=True, decimal_places=5, max_digits=8, null=True, verbose_name="Долгота")),
        migrations.AddField(model_name="irgignote", name="accepted", field=models.BooleanField(default=False, verbose_name="Принято")),
        migrations.AddField(model_name="irgigagencyrequest", name="sent_on", field=models.DateField(blank=True, null=True, verbose_name="Дата запроса")),
        migrations.AddField(model_name="irgigmunipackage", name="case_number", field=models.CharField(blank=True, max_length=32, verbose_name="Дело")),
        migrations.CreateModel(
            name="IrgigCaseEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("case_number", models.CharField(max_length=32, verbose_name="Дело")),
                ("actor", models.CharField(max_length=120, verbose_name="Кто")),
                ("action", models.CharField(max_length=255, verbose_name="Действие")),
                ("comment", models.CharField(blank=True, max_length=500, verbose_name="Комментарий")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_events", to="delayu.subsystem")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="IrgigKrtPaper",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("case_number", models.CharField(max_length=32, verbose_name="Дело")),
                ("kind", models.CharField(choices=[("decision", "Решение о КРТ"), ("contract", "Договор"), ("addendum", "Дополнительное соглашение"), ("ending", "Расторжение"), ("operator", "Соглашение с оператором")], max_length=16, verbose_name="Вид")),
                ("title", models.CharField(max_length=255, verbose_name="Название")),
                ("status", models.CharField(max_length=80, verbose_name="Статус")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_papers", to="delayu.subsystem")),
            ],
            options={"ordering": ["case_number", "kind"]},
        ),
        migrations.CreateModel(
            name="IrgigWorkGroup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("case_number", models.CharField(max_length=32, verbose_name="Дело")),
                ("agenda", models.CharField(blank=True, max_length=255, verbose_name="Повестка")),
                ("protocol", models.CharField(blank=True, max_length=255, verbose_name="Протокол")),
                ("remark", models.CharField(blank=True, max_length=255, verbose_name="Замечание заявителю")),
                ("remark_closed", models.BooleanField(default=False, verbose_name="Замечание снято")),
                ("subsystem", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="irgig_groups", to="delayu.subsystem")),
            ],
            options={"unique_together": {("subsystem", "case_number")}},
        ),
    ]

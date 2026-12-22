import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0118_privatization_family"),
    ]

    operations = [
        migrations.CreateModel(
            name="HousingContractVisit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[
                    ("visit", "Обращение за договором"),
                    ("move_in", "Согласие на вселение"),
                    ("decree", "По постановлению"),
                    ("commercial", "Коммерческий найм"),
                    ("service", "Служебный"),
                    ("court", "По решению суда"),
                ], default="visit", max_length=20)),
                ("visited_on", models.DateField(blank=True, null=True, verbose_name="Дата")),
                ("applicant_name", models.CharField(max_length=255, verbose_name="Заявитель")),
                ("address", models.CharField(blank=True, max_length=500, verbose_name="Адрес")),
                ("phone", models.CharField(blank=True, max_length=64, verbose_name="Телефон")),
                ("result", models.CharField(blank=True, max_length=500, verbose_name="Результат")),
                ("requisites", models.CharField(blank=True, max_length=500, verbose_name="Реквизиты")),
                ("executor", models.CharField(blank=True, max_length=128, verbose_name="Исполнитель")),
                ("basis", models.CharField(blank=True, max_length=500, verbose_name="Основание")),
                ("contract_kind", models.CharField(blank=True, max_length=64, verbose_name="Вид договора")),
                ("related_person", models.CharField(blank=True, max_length=255, verbose_name="Связанное лицо")),
                ("notes", models.TextField(blank=True, verbose_name="Примечание")),
                ("source_sheet", models.CharField(max_length=64)),
                ("source_row", models.PositiveIntegerField()),
                ("subsystem", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="housing_contract_visits",
                    to="delayu.subsystem",
                )),
            ],
            options={
                "verbose_name": "Обращение за договором",
                "verbose_name_plural": "Обращения за договорами",
                "ordering": ["-visited_on", "-source_row"],
            },
        ),
        migrations.AddConstraint(
            model_name="housingcontractvisit",
            constraint=models.UniqueConstraint(
                fields=("subsystem", "source_sheet", "source_row"),
                name="uzhv_contract_visit_source_row",
            ),
        ),
    ]

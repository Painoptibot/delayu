from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0101_merge_uzhv_support_local"),
        ("delayu", "0153_property_stock"),
        ("delayu", "0158_irgig_calendar"),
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
                    ("property", "АИС Имущество"),
                    ("arch", "Архитектура края"),
                ],
                default="generic",
                max_length=32,
                verbose_name="Шаблон отрасли",
            ),
        ),
    ]

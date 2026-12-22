from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0119_contract_visits"),
    ]

    operations = [
        migrations.AddField(
            model_name="housingcontract",
            name="subject",
            field=models.TextField(blank=True, verbose_name="Предмет"),
        ),
    ]

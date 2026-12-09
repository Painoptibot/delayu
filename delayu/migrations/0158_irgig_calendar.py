from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0157_irgig_agency_exchange"),
    ]

    operations = [
        migrations.AddField(
            model_name="irgigpzzdocument",
            name="review_due",
            field=models.DateField(blank=True, null=True, verbose_name="Контроль пересмотра"),
        ),
        migrations.AddField(
            model_name="irgigassignment",
            name="due_on",
            field=models.DateField(blank=True, null=True, verbose_name="Контрольная дата"),
        ),
    ]

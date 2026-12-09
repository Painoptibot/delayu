from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0156_irgig_work"),
    ]

    operations = [
        migrations.AddField(
            model_name="irgigagencyrequest",
            name="subject",
            field=models.CharField(blank=True, max_length=255, verbose_name="Вопрос"),
        ),
        migrations.AddField(
            model_name="irgigagencyrequest",
            name="request_text",
            field=models.CharField(blank=True, max_length=500, verbose_name="Текст запроса"),
        ),
        migrations.AddField(
            model_name="irgigagencyrequest",
            name="answered_on",
            field=models.DateField(blank=True, null=True, verbose_name="Дата ответа"),
        ),
    ]

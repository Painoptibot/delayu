from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0125_mind_map_context"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindlink",
            name="source_side",
            field=models.CharField(blank=True, max_length=8, verbose_name="Сторона начала"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="source_at",
            field=models.FloatField(default=0.5, verbose_name="Место начала"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="target_side",
            field=models.CharField(blank=True, max_length=8, verbose_name="Сторона конца"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="target_at",
            field=models.FloatField(default=0.5, verbose_name="Место конца"),
        ),
    ]

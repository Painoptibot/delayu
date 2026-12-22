from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0126_mind_link_anchor"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindlink",
            name="width",
            field=models.PositiveSmallIntegerField(default=2, verbose_name="Толщина"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="bend",
            field=models.PositiveSmallIntegerField(default=48, verbose_name="Изгиб"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="color",
            field=models.CharField(blank=True, max_length=16, verbose_name="Цвет линии"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="pattern",
            field=models.CharField(default="dashed", max_length=16, verbose_name="Вид линии"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="motion",
            field=models.CharField(blank=True, max_length=16, verbose_name="Анимация"),
        ),
        migrations.AddField(
            model_name="mindlink",
            name="route",
            field=models.CharField(default="curve", max_length=16, verbose_name="Исполнение"),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0128_mind_node_resources"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindnode",
            name="edge_source_side",
            field=models.CharField(blank=True, max_length=8, verbose_name="Сторона родителя"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_source_at",
            field=models.FloatField(default=0.5, verbose_name="Место родителя"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_target_side",
            field=models.CharField(blank=True, max_length=8, verbose_name="Сторона блока"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_target_at",
            field=models.FloatField(default=0.5, verbose_name="Место блока"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_width",
            field=models.PositiveSmallIntegerField(default=2, verbose_name="Толщина ветки"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_bend",
            field=models.PositiveSmallIntegerField(default=48, verbose_name="Изгиб ветки"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_color",
            field=models.CharField(blank=True, max_length=16, verbose_name="Цвет ветки"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_pattern",
            field=models.CharField(default="solid", max_length=16, verbose_name="Вид ветки"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_motion",
            field=models.CharField(blank=True, max_length=16, verbose_name="Анимация ветки"),
        ),
        migrations.AddField(
            model_name="mindnode",
            name="edge_route",
            field=models.CharField(default="tree", max_length=16, verbose_name="Исполнение ветки"),
        ),
    ]

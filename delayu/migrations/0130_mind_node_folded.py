from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0129_mind_node_edge"),
    ]

    operations = [
        migrations.AddField(
            model_name="mindnode",
            name="folded",
            field=models.BooleanField(default=False, verbose_name="Связанные скрыты"),
        ),
    ]

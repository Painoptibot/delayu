from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0109_uzhv_building_address_key"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="municipalbuilding",
            constraint=models.UniqueConstraint(
                fields=("subsystem", "address_key"),
                name="uzhv_building_address_key",
            ),
        ),
    ]

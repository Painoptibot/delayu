from django.db import migrations, models


def unify_addresses(apps, schema_editor):
    from delayu.services.uzhv_address import unify_house_addresses

    unify_house_addresses()


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("delayu", "0108_service_account_snapshot"),
    ]

    operations = [
        migrations.AddField(
            model_name="municipalbuilding",
            name="address_key",
            field=models.CharField(
                blank=True,
                default="",
                max_length=300,
                verbose_name="Ключ адреса",
            ),
        ),
        migrations.RunPython(unify_addresses, migrations.RunPython.noop),
    ]

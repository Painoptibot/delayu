from django.db import migrations, models


def _column_names(schema_editor, table):
    with schema_editor.connection.cursor() as cursor:
        return {
            column.name
            for column in schema_editor.connection.introspection.get_table_description(cursor, table)
        }


def add_address_key(apps, schema_editor):
    Building = apps.get_model("delayu", "MunicipalBuilding")
    table = Building._meta.db_table
    if "address_key" in _column_names(schema_editor, table):
        return
    field = models.CharField(blank=True, default="", max_length=300, verbose_name="Ключ адреса")
    field.set_attributes_from_name("address_key")
    schema_editor.add_field(Building, field)


def fill_address_keys(apps, schema_editor):
    from delayu.services.uzhv_address import parse_house_address

    Building = apps.get_model("delayu", "MunicipalBuilding")
    used = set()
    for building in Building.objects.all().only("id", "subsystem_id", "address", "address_key").order_by("id"):
        key = parse_house_address(building.address).key or f"id-{building.pk}"
        marker = (building.subsystem_id, key)
        if marker in used:
            key = f"{key}#{building.pk}"
        used.add((building.subsystem_id, key))
        if building.address_key != key:
            building.address_key = key
            building.save(update_fields=["address_key"])


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("delayu", "0108_service_account_snapshot"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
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
            ],
            database_operations=[
                migrations.RunPython(add_address_key, migrations.RunPython.noop),
            ],
        ),
        migrations.RunPython(fill_address_keys, migrations.RunPython.noop),
    ]

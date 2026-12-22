from django.db import migrations


def _tables(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        return set(schema_editor.connection.introspection.table_names(cursor))


def _columns(schema_editor, table):
    with schema_editor.connection.cursor() as cursor:
        return {
            column.name
            for column in schema_editor.connection.introspection.get_table_description(cursor, table)
        }


def add_missing_columns(apps, schema_editor):
    """0160 saw the schema before its own fields were registered, so add what is still missing."""
    from django.apps import apps as live_apps

    existing_tables = _tables(schema_editor)
    for model in live_apps.get_models():
        if model._meta.app_label != "delayu" or model._meta.proxy:
            continue
        table = model._meta.db_table
        if table not in existing_tables:
            schema_editor.create_model(model)
            existing_tables.add(table)
            continue
        present = _columns(schema_editor, table)
        for field in model._meta.local_fields:
            if field.column and field.column not in present:
                schema_editor.add_field(model, field)


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0160_sync_runtime_schema"),
    ]

    operations = [
        migrations.RunPython(add_missing_columns, migrations.RunPython.noop),
    ]

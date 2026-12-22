import pytest
from django.core.management import call_command

from delayu.models import Subsystem


@pytest.fixture(autouse=True)
def _runtime_ddl_per_test(db, monkeypatch):
    # Платформа создаёт эти таблицы DDL на лету; транзакция теста их откатывает, флаги готовности — нет.
    from delayu import module_hints
    from delayu.services import cabinet_fields, uzhv_documents

    monkeypatch.setattr(cabinet_fields, "_READY", False)
    monkeypatch.setattr(module_hints, "_HINTS_READY", False)
    monkeypatch.setattr(uzhv_documents, "_PRINT_COLUMNS_READY", False)
    cabinet_fields.ensure_cabinet_field_storage()
    module_hints.ensure_module_hint_table()
    uzhv_documents.ensure_print_template_columns()


@pytest.fixture
def seeded(db):
    call_command("seed_property", "--no-demo-data", verbosity=0)
    return Subsystem.objects.get(code="property-krd")

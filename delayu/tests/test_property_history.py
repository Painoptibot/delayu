from datetime import date
from decimal import Decimal
from itertools import pairwise

import pytest

from delayu.models import Subsystem
from delayu.models_property import PropertyObject, PropertySubject
from delayu.services import property_history as history
from delayu.services.property_objects import (
    change_object,
    exclude_object,
    include_object,
)
from delayu.services.property_registry import next_reg_number
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

D = date


@pytest.fixture
def sub(db):
    return Subsystem.objects.create(code="prop-h", name="Prop", industry_template="property", status="active")


@pytest.fixture
def building(sub):
    return include_object(
        sub,
        kind=PropertyObject.Kind.BUILDING,
        fields={"name": "Здание школы", "address": "ул. Красная, 1", "area": Decimal("1000.50")},
        attrs={"floors": 3, "wall_material": ""},
        included_at=D(2020, 1, 1),
    )


def test_numbering_per_subsection(sub):
    assert next_reg_number(sub, "1.1") == "1.1-000001"
    assert next_reg_number(sub, "1.1") == "1.1-000002"
    assert next_reg_number(sub, "2.3") == "2.3-000001"


def test_include_creates_initial_version(building):
    assert building.reg_number == "1.2-000001"
    assert building.subsection == "1.2"
    assert building.attrs == {"floors": 3}
    v = building.versions.get()
    assert v.valid_from == D(2020, 1, 1) and v.valid_to is None
    assert v.data["area"] == "1000.5"
    assert v.data["attrs.floors"] == 3


def test_change_splits_and_reads_on_date(building):
    change_object(building, fields={"area": Decimal(1200)}, attrs={}, effective=D(2022, 6, 1))
    building.refresh_from_db()
    assert building.area == Decimal(1200)
    assert history.state_on(building, D(2021, 12, 31))["area"] == "1000.5"
    assert history.state_on(building, D(2022, 6, 1))["area"] == "1200"
    assert history.state_on(building, D(2019, 1, 1)) is None
    assert building.versions.count() == 2


def test_no_op_change_returns_none(building):
    assert change_object(building, fields={"name": "Здание школы"}, attrs={}, effective=D(2023, 1, 1)) is None
    assert building.versions.count() == 1


def test_retro_change_propagates_until_field_changes_again(building):
    change_object(building, fields={"address": "ул. Красная, 1/1"}, attrs={}, effective=D(2023, 1, 1))
    change_object(building, fields={"name": "Здание гимназии"}, attrs={}, effective=D(2024, 1, 1))
    # ретро: исправили адрес и название с 2021 года
    change_object(
        building,
        fields={"address": "ул. Красная, 1А", "name": "Здание СОШ № 1"},
        attrs={},
        effective=D(2021, 1, 1),
    )
    s2022 = history.state_on(building, D(2022, 5, 5))
    s2023 = history.state_on(building, D(2023, 5, 5))
    s2024 = history.state_on(building, D(2024, 5, 5))
    assert s2022["address"] == "ул. Красная, 1А"
    assert s2023["address"] == "ул. Красная, 1/1"  # своё изменение 2023 года сохраняется
    assert s2023["name"] == "Здание СОШ № 1"  # исправление названия дошло до 2023
    assert s2024["name"] == "Здание гимназии"
    building.refresh_from_db()
    assert building.name == "Здание гимназии"
    intervals = list(building.versions.order_by("valid_from").values_list("valid_from", "valid_to"))
    for (_, end), (start, _) in pairwise(intervals):
        assert end == start
    assert intervals[-1][1] is None


def test_change_same_day_updates_version(building):
    change_object(building, fields={"area": Decimal(1100)}, attrs={}, effective=D(2022, 1, 1))
    change_object(building, fields={"name": "Новое"}, attrs={"floors": 4}, effective=D(2022, 1, 1))
    assert building.versions.count() == 2
    v = building.versions.get(valid_from=D(2022, 1, 1))
    assert set(v.changed_fields) == {"area", "name", "attrs.floors"}
    building.refresh_from_db()
    assert building.attrs["floors"] == 4


def test_change_before_inclusion_rejected(building):
    with pytest.raises(history.HistoryError):
        change_object(building, fields={"name": "X"}, attrs={}, effective=D(2019, 1, 1))


def test_holder_change_and_history_rows(building, sub):
    holder = PropertySubject.objects.create(subsystem=sub, name="МБОУ СОШ № 1", inn="2310000001")
    change_object(building, fields={"holder": holder}, attrs={}, effective=D(2021, 3, 1))
    building.refresh_from_db()
    assert building.holder_id == holder.pk
    rows = history.history_rows(building)
    assert rows[0]["changes"][0]["new"] == "МБОУ СОШ № 1"


def test_exclude_closes_versions_and_rights(building, sub):
    holder = PropertySubject.objects.create(subsystem=sub, name="МБОУ")
    building.rights.create(kind="operative", holder=holder, date_from=D(2020, 1, 1))
    exclude_object(building, kind="write_off", day=D(2025, 1, 1))
    building.refresh_from_db()
    assert building.status == PropertyObject.Status.EXCLUDED
    assert history.state_on(building, D(2025, 2, 1)) is None
    assert history.state_on(building, D(2024, 12, 31)) is not None
    assert building.rights.get().date_to == D(2025, 1, 1)
    with pytest.raises(history.HistoryError):
        change_object(building, fields={"name": "X"}, attrs={}, effective=D(2025, 6, 1))

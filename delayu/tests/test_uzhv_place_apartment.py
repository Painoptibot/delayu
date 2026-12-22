from decimal import Decimal

import pytest

from delayu.models import Subsystem
from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise
from delayu.services.uzhv_journal import place_apartment


@pytest.fixture
def subsystem(db):
    return Subsystem.objects.create(
        code="uzhv_apt",
        name="УЖВ квартиры",
        industry_template="uzhv",
    )


@pytest.fixture
def building(subsystem):
    return MunicipalBuilding.objects.create(subsystem=subsystem, address="ул. Красная, 10")


@pytest.mark.django_db
def test_new_apartment_is_written_into_the_existing_house(subsystem, building):
    before = MunicipalBuilding.objects.filter(subsystem=subsystem).count()
    result = place_apartment(subsystem, building.pk, "15", "42,5", "2")
    premise = MunicipalPremise.objects.get(pk=result["id"])
    assert result["ok"] is True
    assert result["created"] is True
    assert result["flat"] == "15"
    assert result["total"] == "42.50"
    assert premise.building_id == building.pk
    assert premise.area_sqm == Decimal("42.50")
    assert premise.rooms == 2
    assert premise.status == MunicipalPremise.Status.OCCUPIED
    assert MunicipalBuilding.objects.filter(subsystem=subsystem).count() == before


@pytest.mark.django_db
def test_existing_apartment_is_reused_and_empty_area_is_filled(subsystem, building):
    existing = MunicipalPremise.objects.create(
        building=building,
        number="15",
        status=MunicipalPremise.Status.OCCUPIED,
    )
    result = place_apartment(subsystem, building.pk, "15", "33.1", "1")
    existing.refresh_from_db()
    assert result["created"] is False
    assert result["id"] == existing.pk
    assert existing.area_sqm == Decimal("33.10")
    assert existing.rooms == 1
    assert MunicipalPremise.objects.filter(building=building, number__iexact="15").count() == 1


@pytest.mark.django_db
def test_filled_area_is_not_replaced(subsystem, building):
    MunicipalPremise.objects.create(
        building=building,
        number="15",
        area_sqm=Decimal("40.00"),
        rooms=3,
        status=MunicipalPremise.Status.OCCUPIED,
    )
    result = place_apartment(subsystem, building.pk, "15", "10", "1")
    premise = MunicipalPremise.objects.get(building=building, number="15")
    assert result["created"] is False
    assert premise.area_sqm == Decimal("40.00")
    assert premise.rooms == 3


@pytest.mark.django_db
def test_missing_house_does_not_create_one(subsystem):
    result = place_apartment(subsystem, 0, "15", "40", "2")
    assert result["ok"] is False
    assert MunicipalBuilding.objects.filter(subsystem=subsystem).count() == 0
    assert MunicipalPremise.objects.count() == 0

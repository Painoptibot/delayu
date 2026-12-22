from datetime import date, datetime

import openpyxl
import pytest
from django.core.management import call_command

from delayu.management.commands.import_uzhv_unfit import decision_ref, split_address
from delayu.services.uzhv_unfit_normalize import normalize_unfit_houses
from django.contrib.auth import get_user_model

from delayu.models import Organization, Role, Subsystem, SubsystemMembership

User = get_user_model()
from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise


def test_split_address_does_not_cut_kommunarov():
    house, numbers, _extra = split_address("ул. Коммунаров, 152")
    assert house == "ул. Коммунаров, 152"
    assert numbers == ["дом"]
    house, numbers, _extra = split_address("ул. Коммунаров, 175, кв. 5, 14")
    assert "Коммунаров" in house
    assert numbers == ["5", "14"]
    house, numbers, _extra = split_address("ул. Красная, 1, ком. 4")
    assert house == "ул. Красная, 1"
    assert numbers == ["ком. 4"]


def test_split_address_keeps_apartment_and_locality():
    house, numbers, extra = split_address("ул. Виноградная, 2/1, кв. 72 в пос. Знаменском")
    assert house == "ул. Виноградная, 2/1"
    assert numbers == ["72"]
    assert "Знаменском" in extra

    house, numbers, extra = split_address("ул. 1-го Мая, 13, пом. инв. № 3, 4, 9")
    assert house == "ул. 1-го Мая, 13"
    assert numbers == ["инв. 3", "инв. 4", "инв. 9"]
    assert extra == ""

    house, numbers, _extra = split_address("Красные Зори, 26")
    assert numbers == ["дом"]
    assert decision_ref(5551) == "Постановление № 5551"
    assert decision_ref("202-р") == "№ 202-р"


@pytest.mark.django_db
def test_import_marks_premise_without_touching_emergency_house(tmp_path):
    subsystem = Subsystem.objects.create(code="uzhv", name="УЖВ", industry_template="uzhv")
    building = MunicipalBuilding.objects.create(
        subsystem=subsystem,
        address="ул. Красная, д. 69",
        condition=MunicipalBuilding.Condition.EMERGENCY,
        in_resettlement_program=True,
        reconstruction_program="Постановление № 1 от 01.01.2020",
    )
    MunicipalPremise.objects.create(building=building, number="18", area_sqm="33.50")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "непр ЗВО"
    sheet.append(["№ п/п", "Адрес", "ФИО заявителя", "Вид собственности", "дата признания", "№ постановления", "Примечание"])
    sheet.append([1, "ул. Красная, 69, кв. 18", "Семенов В.Б.", "приватизированная", datetime(2024, 9, 4), 5551, ""])
    sheet.append(
        [
            2,
            "ул. Новая, 5, кв. 1, 2",
            "Иванов И.И.",
            "муниципальная",
            datetime(2020, 1, 2),
            100,
            "пост. от 01.02.2020 № 10 переведена в нежилое",
        ]
    )
    path = tmp_path / "unfit.xlsx"
    workbook.save(path)

    call_command("import_uzhv_unfit", str(path))
    call_command("import_uzhv_unfit", str(path))

    building.refresh_from_db()
    assert building.condition == MunicipalBuilding.Condition.EMERGENCY
    assert building.in_resettlement_program is True
    assert building.reconstruction_program == "Постановление № 1 от 01.01.2020"
    premise = building.premises.get()
    assert premise.number == "18"
    assert premise.unfit_for_living is True
    assert premise.usable_for_purpose is False
    assert premise.unfit_decision_ref == "Постановление № 5551"
    assert premise.unfit_decision_at == date(2024, 9, 4)
    assert premise.area_sqm is not None
    assert premise.unfit_reason.count("Источник:") == 1

    created = MunicipalBuilding.objects.get(address__icontains="Новая")
    assert created.condition == MunicipalBuilding.Condition.OK
    assert created.in_resettlement_program is False
    assert set(created.premises.values_list("number", flat=True)) == {"1", "2"}
    assert "нежилое" in created.premises.get(number="1").unfit_reason


@pytest.mark.django_db
def test_unfit_house_joins_existing_address_and_opens_card(client):
    from django.urls import reverse

    subsystem = Subsystem.objects.create(code="uzhv", name="УЖВ", industry_template="uzhv")
    keeper = MunicipalBuilding.objects.create(
        subsystem=subsystem,
        address="пр. 2-й Стасова, д. 12, Центральный округ",
        latitude="45.035000",
        longitude="38.975000",
    )
    duplicate = MunicipalBuilding.objects.create(
        subsystem=subsystem,
        address="2-му пр. им. Стасова, 12",
        notes="Источник: перечень непригодных на 21.10.2026",
    )
    premise = MunicipalPremise.objects.create(
        building=duplicate,
        number="5а",
        unfit_for_living=True,
        unfit_decision_ref="Постановление № 10",
        unfit_reason="Примечание: снос\nЗаявитель: Иванов И.И.\nИсточник: перечень непригодных на 21.10.2026",
    )
    stats = normalize_unfit_houses(subsystem)
    assert stats["merged"] == 1
    assert not MunicipalBuilding.objects.filter(pk=duplicate.pk).exists()
    premise.refresh_from_db()
    assert premise.building_id == keeper.pk
    assert premise.number == "5А"
    org = Organization.objects.create(subsystem=subsystem, code="uzhv", name="УЖВ")
    role = Role.objects.create(subsystem=subsystem, code="uzhv_resettle_spec", name="Переселение")
    user = User.objects.create_superuser("unfit_admin", "a@example.com", "x")
    SubsystemMembership.objects.create(
        user=user, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    client.force_login(user)
    page = client.get(reverse("uzhv-unfit-premises"))
    assert page.status_code == 200
    assert b"data-uzhv-map" in page.content
    assert b"uzhv-open" in page.content
    card = client.get(reverse("uzhv-unfit-premise-modal", args=[premise.pk]))
    assert card.status_code == 200
    assert "Постановление № 10" in card.content.decode()
    assert "снос" in card.content.decode()

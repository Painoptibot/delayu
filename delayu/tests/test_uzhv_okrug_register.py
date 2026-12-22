from delayu.services.uzhv_okrug_register import (
    REGISTER_EDIT_FIELDS,
    compose_address,
    is_unfit,
    map_header,
    person_names,
    resident_count,
)
from delayu.services.uzhv_roles import fund_edit_denied


def test_header_finds_street_house_and_flat():
    roles = map_header(
        [
            "улица",
            "№ дома",
            "литер",
            "назначение помещения",
            "№ квартиры",
            "площадь квартиры",
            "наименование УК, ТСЖ",
            "ФИО",
            "к-во",
            "приватизация (ФИО, № договора, дата договора",
        ]
    )
    assert roles["street"] == 0
    assert roles["house"] == 1
    assert roles["flat"] == 4
    assert roles["fio"] == 7
    assert roles["area"] == 5


def test_fio_follows_management_company_when_header_is_blank():
    roles = map_header(["улица", "№ дома", "№ квартиры", "наименование УК, ТСЖ"])
    assert roles["fio"] == 4
    assert roles["count"] == 5


def test_privatization_keeps_number_and_date_columns():
    roles = map_header(
        [
            "улица",
            "№ дома",
            "№ квартиры",
            "приватизация (ФИО, № договора, дата договора",
            "",
            "",
            "сведения об исключении из рееста ДМС",
            "доп. Инф.",
        ]
    )
    assert roles["privat"] == 3
    assert roles["privat_number"] == 4
    assert roles["privat_date"] == 5
    assert roles["exclude"] == 6
    assert roles["exclude_extra"] == 7


def test_emergency_flag_accepts_one():
    assert is_unfit("1")
    assert is_unfit("аварийный")
    assert not is_unfit("")
    assert not is_unfit("нет")


def test_address_keeps_district_and_ordinal():
    address = compose_address("1-й Айвазовского", "15", "В", "центральный")
    assert "Айвазовского" in address
    assert "15" in address
    assert "Центральный округ" in address


def test_person_names_skip_placeholders():
    assert person_names("сауми нет") == []
    assert person_names("в сауми нет") == []
    assert person_names("Иванов Иван Иванович") == ["Иванов Иван Иванович"]


def test_resident_count_rejects_dates_and_zero():
    assert resident_count("4") == 4
    assert resident_count("0") is None
    assert resident_count("2015-04-24") is None


def test_register_edit_covers_excel_columns():
    assert "street" in REGISTER_EDIT_FIELDS
    assert "residents" in REGISTER_EDIT_FIELDS
    assert "emergency" in REGISTER_EDIT_FIELDS
    assert "justice_request" in REGISTER_EDIT_FIELDS
    assert "source_file" not in REGISTER_EDIT_FIELDS


def test_register_edit_follows_fund_change_roles():
    assert not fund_edit_denied("uzhv_fund_spec")
    assert not fund_edit_denied("uzhv_admin")
    assert fund_edit_denied("uzhv_inspector")
    assert fund_edit_denied("uzhv_contract_spec")

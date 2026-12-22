from delayu.services.uzhv_address import (
    assign_identity_keys,
    house_options,
    houses_alike,
    parse_house_address,
    split_address,
    street_options,
    streets_alike,
)


def test_hire_and_emergency_spellings_are_one_house():
    hire = parse_house_address("пр. 2-й Стасова, д. 12, Центральный округ")
    emergency = parse_house_address("2-й пр. им. Стасова, 12 литер Д")
    hire.row_id = 1
    emergency.row_id = 2
    keys = assign_identity_keys([hire, emergency])
    assert keys[1] == keys[2]
    assert "Стасова" in hire.display()
    assert "литер Д" in hire.display()


def test_dative_ordinal_matches_nominative_street():
    spoken = parse_house_address("2-му пр. им. Стасова, 91")
    written = parse_house_address("пр. 2-й Стасова, д. 91")
    assert spoken.ordinal == "2-й"
    assert spoken.key == written.key
    assert spoken.display().startswith("пр. 2-й Стасова")


def test_different_districts_stay_different_houses():
    west = parse_house_address("ул. Красная, д. 10, Западный округ")
    center = parse_house_address("ул. Красная, д. 10, Центральный округ")
    west.row_id = 1
    center.row_id = 2
    keys = assign_identity_keys([west, center])
    assert keys[1] != keys[2]


def test_street_suggestion_fills_the_only_house_and_keeps_several_open():
    rows = [
        split_address("ул. Фадеева, д. 429/3, Карасунский округ"),
        split_address("ул. Фадеева, д. 10, Карасунский округ"),
        split_address("ул. Красная, д. 1, Центральный округ"),
    ]
    fadeeva = street_options(rows, "фад")
    assert len(fadeeva) == 1
    assert fadeeva[0]["street"] == "ул. Фадеева"
    assert fadeeva[0]["house"] == ""
    alone = street_options(rows[:1], "Фадеева")
    assert alone[0]["house"] == "д. 429/3"
    assert alone[0]["okrug"] == "Карасунский округ"
    houses = house_options(rows, "Фадеева", "429")
    assert [item["house"] for item in houses] == ["д. 429/3"]
    assert houses_alike("д. 14", "4") is False
    assert streets_alike("ул. Фадеева", "пер. Фадеева") is False

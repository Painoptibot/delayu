from delayu.services.uzhv_normalize import (
    HouseHit,
    address_fingerprint,
    choose_house,
    compose_registration,
    normalize_person_name,
    normalize_premise_number,
    normalize_registration,
    normalize_snils,
    split_registration,
)


def test_person_name_keeps_initials_surname_and_yo():
    assert normalize_person_name("А.А.Булгакова") == "А.А. Булгакова"
    assert normalize_person_name("рябинин") == "Рябинин"
    assert normalize_person_name("ИВАНОВ-ПЕТРОВ") == "Иванов-Петров"
    assert normalize_person_name("Не указано") == "Не указано"
    assert normalize_person_name("ёжикова") == "Ёжикова"
    assert normalize_person_name("а.А.") == "А.А."
    assert normalize_person_name("А. В. рябинин") == "А. В. Рябинин"


def test_legacy_citizen_street_matches_stored_house():
    house = address_fingerprint("Ул Проспект Чекистов, д. 27, Западный округ")
    street, flats, rooms, hint = split_registration(
        "Проспект чекистов ул., д. 27 кв. 13 (МКР ЮБИЛЕЙНЫЙ)"
    )
    assert flats == ["13"]
    assert rooms == []
    assert hint == ""
    assert address_fingerprint(street) == house


def test_flat_and_okrug_hint_leave_the_house_number():
    street, flats, rooms, hint = split_registration("Базовская ул., д. 91 кв. 5, ЦВО")
    assert flats == ["5"]
    assert hint == "центральный"
    assert "91" in street
    assert "кв" not in street.casefold()


def test_registration_uses_the_house_row_and_keeps_the_flat():
    house = HouseHit(
        id=1,
        address="Ул Проспект Чекистов, д. 27, Западный округ",
        district="западный",
        premises=4,
    )
    index = {address_fingerprint(house.address): [house]}
    result = normalize_registration(
        "Проспект чекистов ул., д. 27 кв. 13 (МКР ЮБИЛЕЙНЫЙ)",
        index,
    )
    assert result == "Ул Проспект Чекистов, д. 27, кв. 13, Западный округ"


def test_two_districts_without_a_hint_are_not_guessed():
    west = HouseHit(id=1, address="ул. Азовская, д. 18, Западный округ", district="западный", premises=1)
    east = HouseHit(id=2, address="ул. Азовская, д. 18, Карасунский округ", district="карасунский", premises=1)
    assert choose_house([west, east], "") is None
    assert choose_house([west, east], "карасунский").id == 2


def test_doubled_house_mark_is_the_same_street():
    dirty = address_fingerprint("ул. Снесарева Д Д, д. 2")
    clean = address_fingerprint("ул. Снесарева, д. 2, Карасунский округ")
    street, flats, _, _ = split_registration("им. Снесарева ул., д. д 2 кв. 77")
    assert flats == ["77"]
    assert address_fingerprint(street) == dirty == clean


def test_two_districts_keep_the_street_and_the_flat():
    fingerprint = address_fingerprint("ул. Гагарина, д. 6 корп. 2, Карасунский округ")
    index = {
        fingerprint: [
            HouseHit(1, "ул. Гагарина, д. 6 корп. 2, Карасунский округ", "карасунский", 3),
            HouseHit(2, "ул. Гагарина, д. 6 корп. 2, Прикубанский округ", "прикубанский", 2),
        ]
    }
    assert (
        normalize_registration("Гагарина ул., д. 6 корпус 2 кв. 63", index)
        == "ул. Гагарина, д. 6 корп. 2, кв. 63"
    )


def test_city_prefix_does_not_create_another_street():
    glued = address_fingerprint("ул. Г Краснодар Красная, д. 1")
    clean = address_fingerprint("ул. Красная, д. 1, Прикубанский округ")
    assert glued == clean
    assert address_fingerprint("ул. Краснодарская, д. 32") != clean


def test_flat_is_inserted_before_the_okrug():
    assert (
        compose_registration("ул. Базовская, д. 91, Центральный округ", ["5"], ["2"])
        == "ул. Базовская, д. 91, кв. 5, ком. 2, Центральный округ"
    )


def test_premise_number_and_snils():
    assert normalize_premise_number("6а") == "6А"
    assert normalize_premise_number("комн.  10") == "комн. 10"
    assert normalize_premise_number("б/н") == "б/н"
    assert normalize_snils("12345678901") == "123-456-789 01"
    assert normalize_snils("123-456-789 01") == "123-456-789 01"

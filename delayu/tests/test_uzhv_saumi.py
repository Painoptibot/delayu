import pytest

from delayu.services.uzhv_address import parse_house_address
from datetime import datetime
from decimal import Decimal

from delayu.services.uzhv_saumi import (
    SNAPSHOT_CATALOG,
    SaumiError,
    fact_expressions,
    facts_from,
    field_changes,
    is_residential,
    match_buildings,
    password_literal,
    pick_address,
    pick_column,
    present_value,
    quote_ident,
    redact,
    resolve_building,
)


def test_saumi_official_address_matches_the_fund_line():
    official = (
        "Краснодарский край, г. Краснодар, Центральный внутригородской округ, "
        "ул. Красная, д. 22"
    )
    fund = parse_house_address("ул. Красная, д. 22, Центральный округ")
    assert resolve_building(official, {fund.key: 9}, {fund.identity: [9]}) == 9
    assert pick_address(["ADDRESS_ID", "OFFICIAL_ADDR"]) == "OFFICIAL_ADDR"
    assert pick_address(["ADDRESS_ID"]) == ""


def test_column_picker_stays_inside_known_names():
    columns = ["CAD_NUM", "ADDR_STR", "OBJ_ID"]
    assert pick_column(columns, ("ADDRESS", "ADDR"), ("ADDRESS", "ADDR")) == "ADDR_STR"
    assert pick_column(columns, ("OBJ_ID", "ID")) == "OBJ_ID"


def test_residential_marker_skips_land():
    assert is_residential("жилой дом") is True
    assert is_residential("земельный участок") is False
    assert is_residential("") is None


def test_house_matches_existing_fund_by_address_key():
    address = "ул. Красная, д. 10, Центральный округ"
    parsed = parse_house_address(address)
    found = resolve_building(address, {parsed.key: 7}, {parsed.identity: [7]})
    assert found == 7
    assert resolve_building("земельный участок без номера", {}, {}) is None


def test_same_house_in_two_districts_is_not_guessed():
    spoken = "ул. Красная, д. 10"
    parsed = parse_house_address(spoken)
    assert resolve_building(spoken, {}, {parsed.identity: [1, 2]}) is None


def test_match_keeps_only_residential_houses_already_in_the_fund():
    address = "ул. Красная, д. 10"
    parsed = parse_house_address(address)
    result = match_buildings(
        [
            {"saumi_key": "15", "address": address, "type_name": "МКД", "object_key": "15", "source_table": "BUILDINGS"},
            {"saumi_key": "16", "address": "ул. Красная, д. 11", "type_name": "земельный участок", "object_key": "", "source_table": "BUILDINGS"},
            {"saumi_key": "17", "address": "участок без дома", "type_name": "", "object_key": "", "source_table": "BUILDINGS"},
        ],
        {parsed.key: 4},
        {parsed.identity: [4]},
    )
    assert [item["saumi_key"] for item in result["linked"]] == ["15"]
    assert result["skipped"] == 1
    assert result["unmatched"] == 1


def test_staff_edit_is_queued_as_a_field_change():
    changes = field_changes({"floors": 5, "address": "ул. Красная, д. 10"}, {"floors": 6, "address": "ул. Красная, д. 10"}, ("floors", "address"))
    assert changes == [("floors", "5", "6")]


def test_snapshot_keeps_saumi_facts_off_the_card_fields():
    columns = [column for _side, column, _label in SNAPSHOT_CATALOG]
    assert "ADDRESS_ID" not in columns
    assert "OBJECTS_ID" not in columns
    assert "OFFICIAL_ADDR" not in columns
    assert "SQUARE" in columns
    expressions = fact_expressions("join", ["ID", "SQUARE", "OBJECTS_ID"], ["ID", "OFFICIAL_ADDR", "INVNO"])
    assert expressions == [("o.INVNO", "Инвентарный номер"), ("b.SQUARE", "Общая площадь, м²")]
    assert facts_from([Decimal("120.50"), "Y", None, datetime(1998, 5, 1)], ["Площадь", "Лифт", "Пусто", "Дата"]) == {
        "Площадь": "120.5",
        "Лифт": "Да",
        "Дата": "01.05.1998",
    }
    assert present_value("N") == "Нет"


def test_match_carries_the_saumi_snapshot():
    address = "ул. Красная, д. 10"
    parsed = parse_house_address(address)
    result = match_buildings(
        [
            {
                "saumi_key": "15",
                "address": address,
                "type_name": "МКД",
                "object_key": "15",
                "source_table": "BUILDINGS",
                "snapshot": {"Общая площадь, м²": "100"},
            }
        ],
        {parsed.key: 4},
        {parsed.identity: [4]},
    )
    assert result["linked"][0]["snapshot"] == {"Общая площадь, м²": "100"}
    assert "total_area_sqm" not in result["linked"][0]


def test_saumi_card_uses_tiles_and_keeps_unknown_fields():
    from delayu.services.uzhv_saumi import saumi_presentation

    class Link:
        saumi_key = "15"
        seen_address = "ул. Красная, д. 10"
        snapshot = {
            "Этажность": "5",
            "Год постройки": "1970",
            "Общая площадь, м²": "1000",
            "Квартир по САУМИ": "40",
            "Жилая площадь, м²": "800",
            "Газ": "Да",
            "Лифт": "Нет",
            "Кадастровый номер здания": "23:43",
            "Описание": "Жилой дом",
            "Неизвестное поле": "1",
        }

    view = saumi_presentation(Link())
    assert view["headline"]["floors"] == "5"
    assert view["headline"]["year"] == "1970"
    assert view["headline"]["year_label"] == "Год постройки"
    assert view["headline"]["area"] == "1000"
    titles = [group["title"] for group in view["groups"]]
    assert titles == ["Площади", "Учёт", "Коммуникации", "Текст", "Прочее"]
    utilities = next(group for group in view["groups"] if group["kind"] == "utilities")
    assert [(item["label"], item["on"]) for item in utilities["items"]] == [("Газ", True), ("Лифт", False)]
    labels = [item["label"] for group in view["groups"] for item in group["items"]]
    assert "Год постройки" not in labels
    assert "Год ввода" not in labels


def test_saumi_card_drops_placeholder_date_and_yes_no_notes():
    from delayu.services.uzhv_saumi import saumi_presentation

    class Link:
        saumi_key = "1"
        seen_address = "адрес"
        snapshot = {
            "Год ввода": "1972",
            "Дата ввода": "01.01.1972",
            "Уровень": "Нежилое здание с пристройкой",
            "Количество мест": "Нет",
            "Недвижимость": "Да",
            "Кадастровый номер здания": "23:43",
            "Кадастровый номер объекта": "23:43",
            "Описание": "Отдельностоящее",
            "Газ": "Нет",
            "Канализация": "Да",
        }

    view = saumi_presentation(Link())
    assert view["headline"]["year"] == "1972"
    assert view["headline"]["year_label"] == "Год ввода"
    labels = [item["label"] for group in view["groups"] for item in group["items"]]
    assert "Дата ввода" not in labels
    assert "Год ввода" not in labels
    assert "Количество мест" not in labels
    assert "Недвижимость" in labels
    assert labels.count("Кадастровый номер") == 1
    assert "Уровень" in labels
    assert "Описание" in labels


def test_saumi_brief_rows_keep_filled_house_and_apartment_fields():
    from delayu.services.uzhv_saumi import saumi_brief_rows

    house = saumi_brief_rows(
        {
            "Жилая площадь, м²": "800",
            "Литера": "А",
            "Не проживать": "нет",
            "Пусто": "",
        }
    )
    apartment = saumi_brief_rows(
        {"Жилая площадь, м²": "28", "Этаж": "3", "Кадастровый номер": "23:43"},
        apartment=True,
    )
    assert [row["label"] for row in house] == ["Жилая площадь, м²", "Литера", "Не проживать"]
    assert [row["label"] for row in apartment] == ["Жилая площадь, м²", "Этаж", "Кадастровый номер"]


def test_empty_card_fields_take_saumi_values_and_filled_ones_stay():
    from decimal import Decimal

    from delayu.services.uzhv_saumi import fill_empty_from_saumi

    class Building:
        floors = None
        year_built = 1990
        total_area_sqm = None
        cadastral_number = ""
        residents_count = None
        address = "ул. Красная, д. 10"

    building = Building()
    changed = fill_empty_from_saumi(
        building,
        {
            "Этажность": "9",
            "Год постройки": "1880",
            "Общая площадь, м²": "120.5",
            "Кадастровый номер здания": "23:43:0101010:1",
            "Квартир по САУМИ": "40",
        },
    )
    assert changed == ["floors", "total_area_sqm", "cadastral_number"]
    assert building.floors == 9
    assert building.year_built == 1990
    assert building.total_area_sqm == Decimal("120.50")
    assert building.residents_count is None
    assert building.address == "ул. Красная, д. 10"
    assert fill_empty_from_saumi(building, {"Этажность": "Да"}) == []


def test_fund_list_counts_premises_without_joining_them(monkeypatch):
    from delayu.models import Subsystem
    from delayu.uzhv.fund import housing_fund_queryset
    import delayu.services.uzhv_saumi as saumi

    monkeypatch.setattr(saumi, "ensure_saumi_storage", lambda: None)
    sql = str(housing_fund_queryset(Subsystem(pk=1)).order_by("address")[:20].query)
    assert "LEFT OUTER JOIN" not in sql
    assert "premise_count" in sql
    assert "free_count" in sql


def test_password_is_not_echoed_and_quote_is_rejected():
    assert redact("ORA-01017 for secret-value", "secret-value") == "ORA-01017 for ***"
    assert password_literal("reader-pass") == '"reader-pass"'
    with pytest.raises(SaumiError):
        password_literal('bad"pass')
    with pytest.raises(SaumiError):
        quote_ident("SM.OBJECTS")

from delayu.services.uzhv_fund_hub import (
    card_history_title,
    housing_package_kind,
    package_table_row,
    queue_package_kind,
)
from delayu.services.uzhv_roles import fund_edit_denied
from delayu.services.uzhv_saumi_inbound import (
    current_state_record,
    do_not_live_flag,
    history_title,
)


def test_apartment_card_facts_keep_number_status_and_history():
    title = card_history_title("Приватизация", "12", "2026-01-02")
    assert "12" in title
    assert "2026-01-02" in title
    row = package_table_row("privatization_result", "12", "Положительное решение")
    assert row["kind"] == "Результат приватизации"
    assert row["text"] == "12"


def test_house_card_package_row_uses_service_fields():
    row = package_table_row("hire_status", "", "Найм действует")
    assert row["kind"] == "Статус найма"
    assert row["text"] == "Найм действует"
    assert "field_name" not in row


def test_saumi_history_title_keeps_number_and_date():
    title = history_title("12-А", "2020-01-02", "821", "7")
    assert title == "Вид 821 № 12-А от 2020-01-02 · вид движения 7"
    assert history_title("к 1395", "2005-12-30", "747") == "К документу № к 1395 от 2005-12-30"
    assert history_title("б", "2013-12-31", "2112") == "Движение по учёту № б от 2013-12-31"
    assert history_title("338", "1992-09-28", "741") == "Решение № 338 от 1992-09-28"
    assert (
        history_title("1395", "2005-12-30", "742")
        == "Приказ департамента муниципальной собственности и городских земель № 1395 от 2005-12-30"
    )
    assert history_title("1638", "2013-12-31", "743") == "Постановление № 1638 от 2013-12-31"
    assert history_title("12", "2020-01-02", "6300") == "Договор социального найма жилого помещения № 12 от 2020-01-02"
    assert "субъект" not in title.lower()


def test_closed_and_unfit_marks_come_from_register_state():
    assert do_not_live_flag("Y") is True
    assert do_not_live_flag("N") is False
    state = current_state_record("90", "7", "1", "3", "Y", "2020-01-02")
    assert state["movement_type_id"] == "7"
    assert state["share"] == "1"
    assert state["state_id"] == "3"
    assert state["do_not_live"] is True
    assert state["closed"] is True
    assert "subject" not in state
    assert "pers_account" not in state


def test_court_and_appeal_package_only_when_housing_status_changes():
    assert housing_package_kind("") == ""
    assert housing_package_kind("occupancy") == "occupancy_status"
    assert housing_package_kind("accounting_stop") == "accounting_stop"


def test_queue_provide_and_remove_choose_status_package():
    assert queue_package_kind("provided") == "occupancy_status"
    assert queue_package_kind("removed") == "accounting_stop"
    assert queue_package_kind("queued") == ""


def test_house_snapshot_keeps_living_area_utilities_and_change_doc():
    from delayu.services.uzhv_fund_hub import _house_snapshot

    snapshot = _house_snapshot(
        {
            "floors": 5,
            "square": "1200",
            "living_square": "800",
            "useful_square": "900",
            "help_square": "100",
            "liter": "А",
            "electric": "да",
            "lift": "нет",
            "change_date": "2020-01-02",
            "change_doc": "12-А",
            "info": "кирпичный дом",
            "build_material": "3",
            "is_real_estate": "да",
        }
    )
    assert snapshot["Жилая площадь, м²"] == "800"
    assert snapshot["Литера"] == "А"
    assert snapshot["Электричество"] == "да"
    assert snapshot["Лифт"] == "нет"
    assert snapshot["Документ изменения"] == "12-А"
    assert snapshot["Сведения о здании"] == "кирпичный дом"
    assert snapshot["Материал стен"] == "3"
    assert snapshot["Недвижимость"] == "да"


def test_apartment_snapshot_keeps_living_area_floor_and_cadastral():
    from delayu.services.uzhv_fund_hub import _apartment_snapshot

    snapshot = _apartment_snapshot(
        {
            "square": "42.5",
            "living_square": "28.1",
            "floor": "3",
            "cadastral": "23:43:1:2",
            "change_date": "2021-03-04",
        }
    )
    assert snapshot["Площадь, м²"] == "42.5"
    assert snapshot["Жилая площадь, м²"] == "28.1"
    assert snapshot["Этаж"] == "3"
    assert snapshot["Кадастровый номер"] == "23:43:1:2"
    assert snapshot["Дата изменения"] == "2021-03-04"


def test_saumi_history_date_comes_from_document_title():
    from datetime import date, datetime

    from delayu.services.uzhv_timeline import _saumi_history_date

    class Row:
        title = "Вид 821 № 12-А от 2005-12-30"
        happened_at = datetime(2026, 12, 19, 14, 19)

    assert _saumi_history_date(Row()) == date(2005, 12, 30)


def test_apartment_numbers_sort_as_numbers():
    from delayu.uzhv.fund import premise_sort_key

    numbers = ["1", "10", "100", "11", "2", "2А"]
    assert sorted(numbers, key=premise_sort_key) == ["1", "2", "2А", "10", "11", "100"]


def test_department_role_cannot_edit_fund():
    assert fund_edit_denied("uzhv_contract_spec") is True
    assert fund_edit_denied("uzhv_queue_spec") is True
    assert fund_edit_denied("uzhv_inspector") is True
    assert fund_edit_denied("uzhv_fund_spec") is False
    assert fund_edit_denied("uzhv_viewer") is False

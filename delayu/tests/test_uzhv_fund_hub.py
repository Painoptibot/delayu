from delayu.services.uzhv_fund_hub import package_record
from delayu.services.uzhv_saumi_inbound import (
    address_is_parseable,
    classify_dump_row,
    compose_house_address,
    history_record,
)


def test_package_record_keeps_service_fields():
    row = package_record(
        kind="privatization_result",
        source_module="privatization",
        source_id="17",
        happened_on="2026-01-02",
        decision_number="12",
        file_title="решение.pdf",
        status_text="Договор заключён",
    )
    assert row["kind"] == "privatization_result"
    assert row["source_id"] == "17"
    assert row["happened_on"] == "2026-01-02"
    assert row["decision_number"] == "12"
    assert row["file_title"] == "решение.pdf"
    assert row["status_text"] == "Договор заключён"
    assert "floors" not in row
    assert "address" not in row


def test_standalone_building_is_a_house_and_parts_stay_out():
    assert classify_dump_row("Отдельностоящее здание (пример)", "") == "house"
    assert classify_dump_row("Нежилое помещение", "") == "skip"
    assert classify_dump_row("Этаж", "") == "skip"
    assert classify_dump_row("Подвал", "") == "skip"
    assert classify_dump_row("Жилое помещение", "") == "apartment"
    assert classify_dump_row("Отдельностоящее здание", "12") == "apartment"


def test_house_address_uses_line_or_parenthetical_dump_form():
    line = "ул. Красная, д. 10"
    assert compose_house_address(line, "Отдельностоящее здание (Другая, 1 - 2,А.Б.)") == line
    composed = compose_house_address("", "Отдельностоящее здание (Красная, 10 - 1,А.Б.)")
    assert address_is_parseable(composed)
    assert "10" in composed


def test_history_record_keeps_number_and_date_only():
    row = history_record(5, "12-А", "2020-01-02", 2112, 7, 90)
    assert row["number"] == "12-А"
    assert row["date"] == "2020-01-02"
    assert "explanation" not in row
    assert "pers_account" not in row


def test_match_queue_page_keeps_leftover_rows_visible():
    from delayu.services.uzhv_fund_hub import match_page_bounds

    start, end = match_page_bounds(2, 40, 85)
    assert start == 40
    assert end == 80


def test_fund_list_saumi_facts_sum_apartments_and_count_houses():
    from types import SimpleNamespace
    from delayu.uzhv.fund import fund_list_saumi_facts

    empty = fund_list_saumi_facts([])
    assert empty["saumi_label"] == "нет связи"
    assert empty["saumi_apartments"] is None

    one = fund_list_saumi_facts(
        [SimpleNamespace(saumi_key="38847", snapshot={"Квартир по САУМИ": "5"}, closed_in_saumi=False)]
    )
    assert one["saumi_label"] == "38847"
    assert one["saumi_apartments"] == 5
    assert one["saumi_closed"] == 0

    several = fund_list_saumi_facts(
        [
            SimpleNamespace(
                saumi_key="1",
                snapshot={"Квартир по САУМИ": "4", "Не проживать": "да"},
                closed_in_saumi=True,
            ),
            SimpleNamespace(saumi_key="2", snapshot={"Квартир по САУМИ": "6"}, closed_in_saumi=False),
        ]
    )
    assert several["saumi_count"] == 2
    assert several["saumi_label"] == "2 дома"
    assert several["saumi_apartments"] == 10
    assert several["saumi_closed"] == 1
    assert several["saumi_unfit"] is True


def test_shared_liter_houses_keep_one_fund_house():
    from delayu.services.uzhv_fund_hub import shared_house_action

    assert shared_house_action(shared_key=True, fund_houses=0, ambiguous=False) == "create_one"
    assert shared_house_action(shared_key=True, fund_houses=1, ambiguous=False) == "link_one"
    assert shared_house_action(shared_key=True, fund_houses=2, ambiguous=True) == "queue"
    assert shared_house_action(shared_key=False, fund_houses=0, ambiguous=False) == "unique"


def test_pull_counts_keep_created_skipped_and_ambiguous():
    from delayu.services.uzhv_fund_hub import pull_count_view

    view = pull_count_view(
        {
            "linked": 3,
            "created": 2,
            "refreshed": 4,
            "skipped": 9,
            "unmatched": 5,
            "ambiguous": 1,
            "closed": 6,
        }
    )
    assert view["created"] == 2
    assert view["skipped"] == 9
    assert view["unmatched"] == 5
    assert view["ambiguous"] == 1
    assert view["closed"] == 6

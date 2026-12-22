from datetime import date

import pytest

from delayu.services.uzhv_reception import (
    accept_posted_reception,
    preview_reception_number,
    remember_reception,
    resolve_reception_number,
)


def _cards(*numbers):
    return {"value": [{"FREE_NUM": number, "ISN_DOC": str(index)} for index, number in enumerate(numbers, start=1)]}


def test_empty_number_is_not_sent_to_reception():
    def fetch(number, on):
        raise AssertionError("fetch")

    number, checked = resolve_reception_number("", "22/2842", True, on=date(2026, 12, 16), fetch=fetch)
    assert number == ""
    assert checked is False


def test_already_checked_number_is_kept_without_a_new_request():
    def fetch(number, on):
        raise AssertionError("fetch")

    number, checked = resolve_reception_number(
        "22 / 2842",
        "22/2842",
        True,
        on=date(2026, 12, 16),
        fetch=fetch,
    )
    assert number == "22/2842"
    assert checked is True


def test_single_card_replaces_typed_number_with_reception_spelling():
    seen = {}

    def fetch(number, on):
        seen["number"] = number
        seen["on"] = on
        return _cards("22/2842")

    number, checked = resolve_reception_number(
        "22 / 2842",
        "",
        False,
        on=date(2026, 12, 16),
        fetch=fetch,
    )
    assert number == "22/2842"
    assert checked is True
    assert seen["number"] == "22 / 2842"
    assert seen["on"] == date(2026, 12, 16)


def test_other_cards_from_the_same_answer_do_not_count():
    def fetch(number, on):
        return _cards("10/1", "22/2842", "10/2")

    number, checked = resolve_reception_number("22/2842", "", False, on=None, fetch=fetch)
    assert number == "22/2842"
    assert checked is True


def test_missing_card_blocks_the_number():
    def fetch(number, on):
        return _cards("10/1")

    with pytest.raises(ValueError, match="нет карточки"):
        resolve_reception_number("22/2842", "", False, on=None, fetch=fetch)


def test_two_cards_with_the_same_number_block_the_save():
    def fetch(number, on):
        return _cards("22/2842", "22 / 2842")

    with pytest.raises(ValueError, match="несколько карточек"):
        resolve_reception_number("22/2842", "", False, on=None, fetch=fetch)


def test_unique_card_is_found_when_its_date_differs():
    def fetch(number, on):
        return {"value": [{"FREE_NUM": "22/2905-у", "ISN_DOC": "1", "DOC_DATE": "2026-12-04T00:00:00"}]}

    result = preview_reception_number("22/2905-у", on=date(2026, 12, 1), fetch=fetch)
    assert result["state"] == "found"
    assert result["registered_on"] == "04.12.2026"


def test_matching_date_picks_one_card_among_several_years():
    def fetch(number, on):
        return {
            "value": [
                {"FREE_NUM": "22/2865-у", "ISN_DOC": "1", "DOC_DATE": "2025-10-17T00:00:00"},
                {"FREE_NUM": "22/2865-у", "ISN_DOC": "2", "DOC_DATE": "2026-12-03T00:00:00"},
            ]
        }

    result = preview_reception_number("22/2865-у", on=date(2026, 12, 3), fetch=fetch)
    assert result["state"] == "found"
    assert result["registered_on"] == "03.12.2026"


def test_several_years_without_a_matching_date_are_not_one_card():
    def fetch(number, on):
        return {
            "value": [
                {"FREE_NUM": "22/2865-у", "ISN_DOC": "1", "DOC_DATE": "2025-10-17T00:00:00"},
                {"FREE_NUM": "22/2865-у", "ISN_DOC": "2", "DOC_DATE": "2026-12-03T00:00:00"},
            ]
        }

    result = preview_reception_number("22/2865-у", on=date(2026, 12, 1), fetch=fetch)
    assert result["state"] == "many"


def test_broken_answer_blocks_the_save():
    def fetch(number, on):
        return {"value": "нет"}

    with pytest.raises(ValueError, match="не списком"):
        resolve_reception_number("22/2842", "", False, on=None, fetch=fetch)


def test_missing_card_is_a_warning_and_keeps_the_typed_number():
    def fetch(number, on):
        return _cards("10/1")

    result = preview_reception_number("22/2842", on=None, fetch=fetch)
    assert result["state"] == "missing"
    remembered = remember_reception("22/2842", None, result)
    number, checked = accept_posted_reception("22/2842", on=None, remembered=remembered)
    assert number == "22/2842"
    assert checked is False


def test_found_card_is_remembered_for_the_later_save():
    def fetch(number, on):
        return _cards("22/2842")

    result = preview_reception_number("22 / 2842", on=date(2026, 12, 16), fetch=fetch)
    remembered = remember_reception("22 / 2842", date(2026, 12, 16), result)
    number, checked = accept_posted_reception("22/2842", on=date(2026, 12, 16), remembered=remembered)
    assert number == "22/2842"
    assert checked is True


def test_save_does_not_call_reception_again():
    def fetch(number, on):
        raise AssertionError("fetch")

    number, checked = accept_posted_reception("22/2842", on=None, remembered=None)
    assert number == "22/2842"
    assert checked is False


def test_reception_outage_blocks_the_save():
    def fetch(number, on):
        raise TimeoutError("down")

    with pytest.raises(ValueError, match="не отвечает"):
        resolve_reception_number("22/2842", "", False, on=None, fetch=fetch)

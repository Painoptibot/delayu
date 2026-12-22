from datetime import date
from types import SimpleNamespace

from delayu.services.uzhv_journal import clerk_brief


def line(title, present):
    return SimpleNamespace(title=title, present=present)


def test_unmarked_package_does_not_list_every_document():
    text = clerk_brief(
        [line("Заявление", False), line("Паспорт заявителя", False)],
        number="10-12.290",
        execution=date(2026, 2, 13),
        executor="Казарина Анна",
    )
    assert text["missing"] == []
    assert text["say"] == (
        "В пакете ещё ничего не отмечено. "
        "Плановая дата исполнения — 13.02.2026. "
        "Ведёт Казарина Анна."
    )


def test_gaps_are_counted_for_the_window_and_listed_for_the_memo():
    text = clerk_brief(
        [
            line("Заявление", True),
            line("Паспорт заявителя", False),
            line("Выписка из ЕГРН", False),
        ],
        number="10-12.290",
        execution=date(2026, 2, 13),
        executor="",
    )
    assert text["missing"] == ["Паспорт заявителя", "Выписка из ЕГРН"]
    assert text["say"] == (
        "Дело 10-12.290. Не хватает 2 документа. "
        "Плановая дата исполнения — 13.02.2026."
    )


def test_complete_package_says_so():
    text = clerk_brief(
        [line("Заявление", True)],
        number="",
        execution=None,
        executor="Казарина Анна",
    )
    assert text["complete"] is True
    assert text["missing"] == []
    assert text["say"] == "Комплект документов полный. Ведёт Казарина Анна."

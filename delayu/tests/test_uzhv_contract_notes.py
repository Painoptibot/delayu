from delayu.services.uzhv_contract_notes import present_contract_notes


def test_glued_privatization_note_splits_into_fields():
    note = present_contract_notes(
        "ugv:pr_service:29712Результат: ОтказДата исполнения: 24.01.2022"
        "Номер решения: 56/22Сотрудник: Масалыкина И.В."
    )
    assert note["prose"] == ""
    assert [(row["label"], row["value"]) for row in note["rows"]] == [
        ("Результат", "Отказ"),
        ("Дата исполнения", "24.01.2022"),
        ("Номер решения", "56/22"),
        ("Сотрудник", "Масалыкина И.В."),
    ]


def test_hire_note_and_free_text_stay_apart():
    note = present_contract_notes(
        "ugv:re_dogovor:2272Вид договора: Соц.найм"
        "Основание заключения: Постановление № 8791 от 29.10.2010г."
    )
    assert note["rows"][0] == {"label": "Вид договора", "value": "Соц.найм"}
    assert note["rows"][1]["value"].startswith("Постановление")


def test_plain_note_is_left_as_prose():
    note = present_contract_notes("Свободная пометка без полей")
    assert note["rows"] == []
    assert note["prose"] == "Свободная пометка без полей"

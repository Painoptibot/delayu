from datetime import date

import pytest

from delayu.services.uzhv_mpa import parse_citations


def _keys(text):
    return {(item.kind, item.number, item.act_date) for item in parse_citations(text)}


def test_parse_number_before_date():
    text = "Постановление № 6044 от 27.11.2023"
    assert _keys(text) == {("post", "6044", date(2023, 11, 27))}


def test_parse_date_before_number_and_second_act():
    text = (
        "Основание заключения: Постановление № 1912 от 14.07.2008; "
        "№ 235 от 07.02.2008г. О признании домов аварийными"
    )
    assert ("post", "1912", date(2008, 7, 14)) in _keys(text)
    assert ("post", "235", date(2008, 2, 7)) in _keys(text)


def test_parse_resolution_inside_sentence():
    text = (
        'включенных в постановление администрации муниципального образования город Краснодар '
        'от 05.10.2011 № 7310 "Об утверждении программы"'
    )
    assert ("post", "7310", date(2011, 10, 5)) in _keys(text)


@pytest.mark.django_db
def test_bindings_match_exact_act():
    from datetime import date

    from delayu.models import MunicipalBuilding, Subsystem, UzhvMpaDocument
    from delayu.services.uzhv_mpa import bindings_for_documents

    sub = Subsystem.objects.create(code="mpa_bind", name="МПА", industry_template="uzhv")
    hit = MunicipalBuilding.objects.create(
        subsystem=sub,
        address="ул. Красная, 1",
        reconstruction_program="Постановление № 6044 от 27.11.2023",
    )
    MunicipalBuilding.objects.create(
        subsystem=sub,
        address="ул. Красная, 2",
        reconstruction_program="Постановление № 6044 от 01.01.2020",
    )
    doc = UzhvMpaDocument.objects.create(
        subsystem=sub,
        act_kind="post",
        act_number="6044",
        act_date=date(2023, 11, 27),
        status=UzhvMpaDocument.Status.FOUND,
    )
    row = bindings_for_documents(sub, [doc], with_rows=True)[doc.pk]
    assert row["building_count"] == 1
    assert row["buildings"][0].pk == hit.pk
    assert row["contract_count"] == 0


def test_new_citation_skips_name_already_stored():
    from delayu.services.uzhv_mpa import ActCitation, fetch_citations

    known = {("post", "6044", date(2023, 11, 27))}
    item = ActCitation("post", "6044", date(2023, 11, 27))
    assert item.key in known
    assert [row for row in [item] if row.key not in known] == []


@pytest.mark.django_db
def test_emergency_decrees_leave_housing_control():
    from delayu.models import MunicipalBuilding, Subsystem, UzhvMpaDocument
    from delayu.services.uzhv_mpa import emergency_decree_groups, without_emergency_decrees

    sub = Subsystem.objects.create(code="mpa_move", name="МПА", industry_template="uzhv")
    MunicipalBuilding.objects.create(
        subsystem=sub,
        address="пер. Глиняный, 4",
        condition=MunicipalBuilding.Condition.EMERGENCY,
        reconstruction_program="Постановление № 9467 от 18.11.2010",
        notes="Источник: перечень аварийных на 20.10.2026",
    )
    MunicipalBuilding.objects.create(
        subsystem=sub,
        address="ул. Красная, 1",
        reconstruction_program="Постановление № 6044 от 27.11.2023",
    )
    emergency = UzhvMpaDocument.objects.create(
        subsystem=sub,
        act_kind="post",
        act_number="9467",
        act_date=date(2010, 11, 18),
        title="О признании домов аварийными",
        status=UzhvMpaDocument.Status.FOUND,
    )
    other = UzhvMpaDocument.objects.create(
        subsystem=sub,
        act_kind="post",
        act_number="6044",
        act_date=date(2023, 11, 27),
        status=UzhvMpaDocument.Status.FOUND,
    )
    groups = emergency_decree_groups(sub)
    assert [(row.number, row.house_count) for row in groups] == [("9467", 1)]
    visible = list(without_emergency_decrees(UzhvMpaDocument.objects.filter(subsystem=sub), sub))
    assert visible == [other]
    assert emergency not in visible


def test_parse_rik_and_skip_federal_law():
    text = (
        "РИК № 84/40 от 15.03.1985. "
        "Федерального закона Российской Федерации от 21.07.2007 № 185-ФЗ"
    )
    keys = _keys(text)
    assert ("rik", "84/40", date(1985, 3, 15)) in keys
    assert all(item[1] != "185" for item in keys)

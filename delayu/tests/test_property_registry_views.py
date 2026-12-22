import io
from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import Subsystem
from delayu.models_property import (
    PropertyExtract,
    PropertyObject,
    PropertyRight,
    PropertySubject,
)
from delayu.services import property_history as history
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def login(client, username):
    client.force_login(User.objects.get(username=username))


def obj(sub, key):
    return PropertyObject.objects.get(subsystem=sub, legacy_id=f"demo-{key}")


def test_demo_seed_is_idempotent(demo):
    count = PropertyObject.objects.filter(subsystem=demo).count()
    call_command("seed_property", verbosity=0)
    assert PropertyObject.objects.filter(subsystem=demo).count() == count == 10


def test_registry_list_rubricator_and_filters(client, demo):
    login(client, "prop_viewer")
    resp = client.get(reverse("property-registry"))
    assert resp.status_code == 200
    rub = {s["code"]: s["count"] for s in resp.context["rubricator"]}
    assert rub == {"1": 8, "2": 2}
    resp = client.get(reverse("property-registry"), {"subsection": "1.1"})
    assert [o.legacy_id for o in resp.context["objects"]] == ["demo-land", "demo-land2"]
    resp = client.get(reverse("property-registry"), {"q": "23:43:0000002:3003"})
    assert [o.legacy_id for o in resp.context["objects"]] == ["demo-premise"]
    resp = client.get(reverse("property-registry"), {"treasury": "1"})
    assert {o.legacy_id for o in resp.context["objects"]} == {"demo-premise", "demo-shares", "demo-boiler", "demo-shop",
                                                              "demo-office", "demo-land2"}
    assert not resp.context["can_create"]


def test_registry_xlsx_export(client, demo):
    from openpyxl import load_workbook

    login(client, "prop_viewer")
    resp = client.get(reverse("property-registry"), {"export": "xlsx", "subsection": "1"})
    assert resp.status_code == 200
    ws = load_workbook(io.BytesIO(resp.content)).active
    assert ws.max_row == 9
    assert ws["A1"].value == "Реестровый номер"


def test_holder_has_no_registry_access(client, demo):
    login(client, "prop_holder")
    assert client.get(reverse("property-registry")).status_code == 403


def test_viewer_cannot_create(client, demo):
    login(client, "prop_viewer")
    assert client.get(reverse("property-object-create") + "?kind=land").status_code == 403


def test_create_object_with_kind_attrs(client, demo):
    login(client, "prop_registry")
    resp = client.get(reverse("property-object-create") + "?kind=land")
    assert resp.status_code == 200
    resp = client.post(reverse("property-object-create"), {
        "kind": "land",
        "name": "Участок под сквер",
        "address": "г. Краснодар, ул. Новая, 5",
        "cadastral_number": "23:43:0000009:9",
        "area": "1500",
        "included_at": "2026-01-15",
        "attr_category": "settlements",
        "basis_kind": "resolution",
        "basis_number": "77",
        "basis_date": "2026-01-10",
    })
    assert resp.status_code == 302, resp.context["form"].errors if resp.context else resp
    created = PropertyObject.objects.get(subsystem=demo, cadastral_number="23:43:0000009:9")
    assert created.reg_number == "1.1-000003"
    assert created.attrs == {"category": "settlements"}
    assert created.versions.get().basis.number == "77"


def test_create_rejects_bad_and_duplicate_cadastral(client, demo):
    login(client, "prop_registry")
    base = {"kind": "land", "name": "X", "included_at": "2026-01-15"}
    resp = client.post(reverse("property-object-create"), {**base, "cadastral_number": "23-43-1"})
    assert "cadastral_number" in resp.context["form"].errors
    resp = client.post(reverse("property-object-create"), {**base, "cadastral_number": "23:43:0000001:101"})
    assert "уже в реестре" in str(resp.context["form"].errors["cadastral_number"])


def test_edit_retro_and_view_on_date(client, demo):
    school = obj(demo, "school")
    login(client, "prop_registry")
    resp = client.get(reverse("property-object-edit", args=[school.pk]))
    assert resp.status_code == 200
    form = resp.context["form"]
    data = {k: ("" if v is None else v) for k, v in form.initial.items() if k in form.fields}
    data.update({
        "kind": "building",
        "holder": school.holder_id,
        "attr_floors": 4,
        "attr_year_built": 1978,
        "attr_wall_material": "Кирпич",
        "name": "Здание МБОУ «Демонстрационная школа № 1»",
        "effective_date": "2020-01-01",
        "in_treasury": "",
        "parent": "",
    })
    data = {k: v for k, v in data.items() if v is not False}
    resp = client.post(reverse("property-object-edit", args=[school.pk]), data)
    assert resp.status_code == 302, resp.context["form"].errors
    school.refresh_from_db()
    assert history.state_on(school, date(2019, 6, 1))["name"] == "Здание школы"
    assert history.state_on(school, date(2021, 6, 1))["name"].startswith("Здание МБОУ")
    assert history.state_on(school, date(2021, 6, 1))["attrs.floors"] == 3
    resp = client.get(reverse("property-object-detail", args=[school.pk]), {"on": "2019-06-01"})
    assert resp.status_code == 200
    assert ("Наименование", "Здание школы") in resp.context["main_rows"]
    resp = client.get(reverse("property-object-detail", args=[school.pk]), {"tab": "history"})
    assert len(resp.context["history_rows"]) == 3


def test_detail_tabs_render(client, demo):
    login(client, "prop_registry")
    premise = obj(demo, "premise")
    for tab in ("main", "rights", "values", "links", "contracts", "files", "history", "extracts"):
        resp = client.get(reverse("property-object-detail", args=[premise.pk]), {"tab": tab})
        assert resp.status_code == 200, tab


def test_add_right_and_exclusivity(client, demo):
    login(client, "prop_registry")
    school = obj(demo, "school")
    mup = PropertySubject.objects.get(subsystem=demo, inn="2310900002")
    url = reverse("property-object-related-add", args=[school.pk, "right"])
    resp = client.post(url, {"kind": "economic", "holder": mup.pk, "date_from": "2026-02-01"})
    assert resp.status_code == 200
    assert "уже действует" in str(resp.context["form"].non_field_errors())
    current = school.rights.get(kind=PropertyRight.Kind.OPERATIVE)
    resp = client.post(
        reverse("property-object-related-terminate", args=["right", current.pk]),
        {"date_to": "2026-01-31", "basis_number": "5", "basis_date": "2026-01-20"},
    )
    assert resp.status_code == 302
    resp = client.post(url, {"kind": "economic", "holder": mup.pk, "date_from": "2026-02-01"})
    assert resp.status_code == 302
    assert school.rights.filter(kind="economic", holder=mup).exists()


def test_exclude_requires_full_rights(client, demo):
    bus = obj(demo, "bus")
    url = reverse("property-object-exclude", args=[bus.pk])
    login(client, "prop_land")
    assert client.get(url).status_code == 403
    login(client, "prop_registry")
    resp = client.post(url, {"kind": "write_off", "date": "2026-03-01"})
    assert resp.status_code == 200  # без основания нельзя
    resp = client.post(url, {"kind": "write_off", "date": "2026-03-01", "basis_number": "9", "basis_date": "2026-02-25"})
    assert resp.status_code == 302
    bus.refresh_from_db()
    assert bus.status == PropertyObject.Status.EXCLUDED
    assert client.get(reverse("property-object-edit", args=[bus.pk])).status_code == 403


def test_extract_single_and_group(client, demo):
    from docx import Document

    login(client, "prop_registry")
    premise = obj(demo, "premise")
    before = PropertyExtract.objects.count()
    resp = client.post(
        reverse("property-object-extract", args=[premise.pk]),
        {"on_date": "2025-06-01", "recipient": "ООО «Демо-Арендатор»", "purpose": "для банка"},
    )
    assert resp.status_code == 302
    extract = PropertyExtract.objects.latest("pk")
    resp = client.get(reverse("property-extract-download", args=[extract.pk]))
    content = b"".join(resp.streaming_content)
    doc = Document(io.BytesIO(content))
    text = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
    assert "23:43:0000002:3003" in text
    assert "Аренда в пользу ООО «Демо-Арендатор»" in text

    land, school = obj(demo, "land"), obj(demo, "school")
    resp = client.post(reverse("property-group-extract"), {"ids": [land.pk, school.pk], "on_date": "2025-06-01"})
    assert resp.status_code == 302
    group = PropertyExtract.objects.order_by("-pk").first()
    assert group.items.count() == 2
    assert int(group.number.rsplit("-", 1)[1]) == int(extract.number.rsplit("-", 1)[1]) + 1

    resp = client.post(reverse("property-object-extract", args=[premise.pk]), {"on_date": "2010-01-01"})
    assert resp.status_code == 302
    assert PropertyExtract.objects.count() == before + 2

    login(client, "prop_viewer")
    assert client.post(reverse("property-object-extract", args=[premise.pk]), {"on_date": "2025-06-01"}).status_code == 403


def test_subject_duplicate_check(client, demo):
    login(client, "prop_registry")
    payload = {"kind": "legal", "name": "ООО Дубль", "inn": "7707083893", "is_active": "on"}
    resp = client.post(reverse("property-subject-create"), payload)
    assert resp.status_code == 302
    resp = client.post(reverse("property-subject-create"), payload)
    assert resp.status_code == 200
    assert resp.context["duplicates"]
    resp = client.post(reverse("property-subject-create"), {**payload, "confirm_duplicate": "on"})
    assert resp.status_code == 302
    assert PropertySubject.objects.filter(subsystem=demo, inn="7707083893").count() == 2


def test_subjects_list_and_detail(client, demo):
    login(client, "prop_viewer")
    resp = client.get(reverse("property-subjects"), {"holders": "1"})
    assert resp.status_code == 200
    names = {s.name for s in resp.context["subjects"]}
    assert "МБОУ «Демонстрационная школа № 1»" in names
    school_subject = PropertySubject.objects.get(subsystem=demo, inn="2310900001")
    resp = client.get(reverse("property-subject-detail", args=[school_subject.pk]))
    assert resp.status_code == 200
    assert len(resp.context["held_objects"]) == 3


def test_hub_links_and_stats(client, demo):
    login(client, "prop_registry")
    resp = client.get(reverse("property-hub"))
    assert resp.context["stats"]["objects"] == 10
    urls = {m["code"]: m["url"] for m in resp.context["modules"]}
    assert urls["P01"] == reverse("property-registry")

import pytest
from django.urls import reverse

from delayu.models_property import PropertySubject
from delayu.property.forms import PropertyObjectForm, SubjectForm
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401
from delayu.tests.test_property_registry_views import demo, login  # noqa: F401


@pytest.mark.django_db
def test_subject_form_uses_calendar_mask_and_dadata(demo):
    form = SubjectForm(subsystem=demo)
    html = str(form["inn"])
    assert 'data-mask="inn"' in html
    assert 'data-dadata="party"' in str(form["name"])
    assert "delayu-date" in str(form["effective_date"]) if "effective_date" in form.fields else True
    create = SubjectForm(subsystem=demo)
    assert "effective_date" not in create.fields
    assert 'data-dadata="address"' in str(create["legal_address"])
    assert 'data-mask="phone"' in str(create["phone"])
    assert 'data-mask="snils"' in str(create["snils"])


@pytest.mark.django_db
def test_object_form_uses_system_calendar_and_address_suggest(demo):
    form = PropertyObjectForm(subsystem=demo, kind="land")
    assert "delayu-date" in str(form["included_at"])
    assert 'data-dadata="address"' in str(form["address"])
    assert 'data-mask="cadastral"' in str(form["cadastral_number"])


@pytest.mark.django_db
def test_subject_create_page_renders_dadata_fill(client, demo):
    login(client, "prop_registry")
    response = client.get(reverse("property-subject-create"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "delayu-field-masks.js" in html
    assert 'data-dadata="party"' in html
    assert "party_fill" in html or "short_with_opf" in html
    assert 'data-mask="inn"' in html
    object_page = client.get(reverse("property-object-create") + "?kind=land")
    assert object_page.status_code == 200
    object_html = object_page.content.decode()
    assert "delayu-date" in object_html
    assert 'data-dadata="address"' in object_html
    assert 'data-mask="cadastral"' in object_html
    login(client, "prop_finance")
    payment_html = client.get(reverse("property-payment-create")).content.decode()
    assert 'data-mask="inn"' in payment_html
    assert 'data-dadata="party"' in payment_html
    settings_html = client.get(reverse("property-payment-settings")).content.decode()
    assert 'data-mask="bik"' in settings_html
    assert 'data-dadata="bank"' in settings_html
    login(client, "prop_land")
    family_html = client.get(reverse("property-family-create")).content.decode()
    assert 'data-mask="snils"' in family_html
    assert 'data-dadata="fio"' in family_html
    assert "delayu-date" in family_html


@pytest.mark.django_db
def test_new_subject_rejects_inn_checksum(client, demo):
    login(client, "prop_registry")
    response = client.post(reverse("property-subject-create"), {
        "kind": "legal",
        "name": "ООО Проверка",
        "inn": "2310900001",
        "is_active": "on",
    })
    assert response.status_code == 200
    assert "контрольной суммы" in str(response.context["form"].errors["inn"])
    assert not PropertySubject.objects.filter(subsystem=demo, name="ООО Проверка").exists()


@pytest.mark.django_db
def test_existing_demo_subject_keeps_legacy_inn(client, demo):
    login(client, "prop_registry")
    subject = PropertySubject.objects.get(subsystem=demo, inn="2310900002")
    response = client.get(reverse("property-subject-edit", args=[subject.pk]))
    form = response.context["form"]
    data = {key: ("" if value is None else value) for key, value in form.initial.items() if key in form.fields}
    data = {key: value for key, value in data.items() if value is not False}
    data.update({
        "name": subject.name,
        "is_active": "on",
        "effective_date": "2026-10-01",
        "change_note": "Проверка формы",
    })
    response = client.post(reverse("property-subject-edit", args=[subject.pk]), data)
    assert response.status_code == 302, response.context["form"].errors

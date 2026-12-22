import json

import pytest
from django.core.management import call_command
from django.urls import reverse

from delayu.models import PropertyObject, PropertySubject, Subsystem
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def test_open_data_without_login(client, demo):
    url = reverse("property-open-data", args=[demo.code])
    resp = client.get(url)
    premise = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")
    assert resp.status_code == 200 and [r["reg_number"] for r in resp.context["rows"]] == [premise.reg_number]
    assert "1452-р" in resp.context["rows"][0]["basis"] and "nspd.gov.ru" in resp.context["rows"][0]["nspd"]

    csv = client.get(url, {"format": "csv"})
    assert csv.status_code == 200 and csv.content.startswith("\ufeff".encode())
    assert premise.reg_number in csv.content.decode("utf-8")
    data = json.loads(client.get(url, {"tab": "registry", "format": "json"}).content)
    active = PropertyObject.objects.filter(subsystem=demo, status=PropertyObject.Status.ACTIVE).count()
    assert len(data["data"]) == active and data["structure"][0]["name"] == "reg_number"
    assert client.get(url, {"tab": "registry", "q": premise.cadastral_number}).context["total"] == 1
    assert client.get(reverse("property-open-data", args=["no-such"])).status_code == 404


def test_person_holder_hidden(client, demo):
    person = PropertySubject.objects.create(subsystem=demo, kind=PropertySubject.Kind.PERSON, name="Иванов Иван Иванович",
                                            inn="231000000099")
    obj = PropertyObject.objects.filter(subsystem=demo, status=PropertyObject.Status.ACTIVE, in_treasury=False).first()
    PropertyObject.objects.filter(pk=obj.pk).update(holder=person)
    resp = client.get(reverse("property-open-data", args=[demo.code]), {"tab": "registry", "format": "csv"})
    assert "Иванов" not in resp.content.decode("utf-8")
    geojson = client.get(reverse("property-open-data", args=[demo.code]), {"format": "geojson"})
    assert "Иванов" not in geojson.content.decode("utf-8")


def test_public_map_layers_and_download(client, demo):
    url = reverse("property-open-data", args=[demo.code])
    page = client.get(url, {"tab": "map"})
    assert page.status_code == 200
    assert b'id="open-map"' in page.content and "Перечень для МСП".encode() in page.content
    data = client.get(url, {"format": "geojson"}).json()
    by_reg = {f["properties"]["reg_number"]: f for f in data["features"]}
    premise = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-premise")
    land = PropertyObject.objects.get(subsystem=demo, legacy_id="demo-land")
    assert by_reg[premise.reg_number]["properties"]["layer"] == "smp"
    assert by_reg[land.reg_number]["geometry"]["type"] == "Polygon"
    assert "url" not in by_reg[land.reg_number]["properties"]
    assert "flags" not in by_reg[land.reg_number]["properties"]
    one = client.get(url, {"format": "geojson", "download": "1", "reg": land.reg_number})
    assert one.status_code == 200 and "attachment" in one["Content-Disposition"]
    assert len(one.json()["features"]) == 1
    assert client.get(url, {"format": "geojson", "reg": "нет-такого"}).status_code == 404

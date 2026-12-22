"""Контуры объектов: разбор GeoJSON, геометрия, проверки, карта, права и журнал."""

import json
import math

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import AuditLog, Subsystem
from delayu.models_property import (
    PropertyGeoZone,
    PropertyObject,
    PropertyObjectContour,
    PropertyObjectPoint,
)
from delayu.models_property_ops import PropertyOpsQueue
from delayu.services import property_geo as geo
from delayu.services import property_nspd as nspd
from delayu.services import property_ops as ops
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def no_2fa(monkeypatch):
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda *a, **k: False)


def login(client, username):
    client.force_login(User.objects.get(username=username))


def obj(demo, key):
    return PropertyObject.objects.get(subsystem=demo, legacy_id=f"demo-{key}")


def rect(lat, lng, width, height):
    dlat = height / 2 / 111320
    dlng = width / 2 / (111320 * math.cos(math.radians(lat)))
    ring = [[lng - dlng, lat - dlat], [lng + dlng, lat - dlat], [lng + dlng, lat + dlat],
            [lng - dlng, lat + dlat], [lng - dlng, lat - dlat]]
    return {"type": "Polygon", "coordinates": [ring]}


def shifted(geometry, dx_m=0.0, dy_m=0.0):
    ring = geometry["coordinates"][0]
    lat = ring[0][1]
    return {"type": "Polygon", "coordinates": [[
        [x + dx_m / (111320 * math.cos(math.radians(lat))), y + dy_m / 111320] for x, y in ring]]}


# ---- чистая геометрия -------------------------------------------------------------------------

def test_area_and_contains():
    g = geo.parse_geometry(rect(45.035, 38.975, 100, 50))
    assert geo.area_m2(g) == pytest.approx(5000, rel=0.01)
    assert geo.contains(g, 45.035, 38.975)
    assert not geo.contains(g, 45.040, 38.975)


def test_hole_is_subtracted_and_excluded_from_contains():
    outer = rect(45.035, 38.975, 100, 100)["coordinates"][0]
    hole = rect(45.035, 38.975, 20, 20)["coordinates"][0]
    g = geo.parse_geometry({"type": "Polygon", "coordinates": [outer, hole]})
    assert geo.area_m2(g) == pytest.approx(10000 - 400, rel=0.01)
    assert not geo.contains(g, 45.035, 38.975)
    assert geo.contains(g, 45.0353, 38.975)


def test_parse_accepts_feature_and_closes_ring():
    ring = rect(45.035, 38.975, 40, 40)["coordinates"][0][:-1]
    g = geo.parse_geometry({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}})
    assert g["coordinates"][0][0] == g["coordinates"][0][-1]


def test_parse_merges_feature_collection_into_multipolygon():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": rect(45.035, 38.975, 30, 30)},
        {"type": "Feature", "geometry": rect(45.036, 38.976, 30, 30)}]}
    assert geo.parse_geometry(fc)["type"] == "MultiPolygon"


@pytest.mark.parametrize("bad, message", [
    ("не json", "прочитать"),
    ({"type": "Point", "coordinates": [38.9, 45.0]}, "Polygon"),
    ({"type": "Polygon", "coordinates": [[[38.9, 45.0], [38.91, 45.0]]]}, "трёх"),
    ({"type": "Polygon", "coordinates": [[[10.0, 10.0], [10.1, 10.0], [10.1, 10.1], [10.0, 10.0]]]}, "вне границ"),
    ({"type": "Polygon", "coordinates": [[[45.0, 38.9], [45.0, 38.91], [45.01, 38.91], [45.0, 38.9]]]}, "перепутаны"),
    ({"type": "Polygon", "coordinates": [[[38.9, 45.0], [38.91, 45.01], [38.91, 45.0], [38.9, 45.01], [38.9, 45.0]]]},
     "самопересека"),
    ({"type": "Polygon", "coordinates": [[[38.9, 45.0], [38.9, 45.0], [38.9, 45.0], [38.9, 45.0]]]}, "метр"),
])
def test_parse_rejects_bad_input(bad, message):
    with pytest.raises(geo.GeoError, match=message):
        geo.parse_geometry(bad)


def test_web_mercator_input_is_converted():
    r = 6378137.0
    lon, lat = 38.975, 45.035
    x = r * math.radians(lon)
    y = r * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    d = 50.0
    g = geo.parse_geometry({"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]})
    first = g["coordinates"][0][0]
    assert first[0] == pytest.approx(lon, abs=1e-5) and first[1] == pytest.approx(lat, abs=1e-5)


def test_interior_point_of_concave_polygon_is_inside():
    u_shape = {"type": "Polygon", "coordinates": [[
        [38.9700, 45.0300], [38.9730, 45.0300], [38.9730, 45.0330], [38.9720, 45.0330], [38.9720, 45.0305],
        [38.9710, 45.0305], [38.9710, 45.0330], [38.9700, 45.0330], [38.9700, 45.0300]]]}
    g = geo.parse_geometry(u_shape)
    assert geo.contains(g, *geo.interior_point(g))


def test_overlap_nested_adjacent_and_disjoint():
    base = geo.parse_geometry(rect(45.035, 38.975, 100, 100))
    inner = geo.parse_geometry(rect(45.035, 38.975, 20, 20))
    half = geo.parse_geometry(shifted(rect(45.035, 38.975, 100, 100), dx_m=50))
    neighbour = geo.parse_geometry(shifted(rect(45.035, 38.975, 100, 100), dx_m=100))
    far = geo.parse_geometry(rect(45.060, 38.990, 100, 100))
    assert geo.overlap_area_m2(base, inner) == pytest.approx(400, rel=0.1)
    assert geo.overlap_area_m2(base, half) == pytest.approx(5000, rel=0.05)
    assert geo.overlap_area_m2(base, neighbour) == 0
    assert geo.overlap_area_m2(base, far) == 0
    assert geo.overlap_area_m2(base, base) == pytest.approx(10000, rel=0.05)


# ---- НСПД -------------------------------------------------------------------------------------

def test_nspd_disabled_by_default(monkeypatch):
    monkeypatch.delenv("PROPERTY_NSPD_ENABLED", raising=False)
    with pytest.raises(geo.GeoError, match="не подключён"):
        nspd.fetch_contour("23:43:0000001:101")


def test_nspd_pick_requires_matching_cadastral_number():
    payload = {"data": {"features": [{"type": "Feature", "properties": {"options": {"cad_num": "23:43:0000001:999"}},
                                      "geometry": rect(45.035, 38.975, 30, 30)}]}}
    with pytest.raises(geo.GeoError, match="не найден"):
        nspd.pick_geometry(payload, "23:43:0000001:101")
    payload["data"]["features"][0]["properties"]["options"]["cad_num"] = "23:43:0000001:101"
    assert nspd.pick_geometry(payload, "23:43:0000001:101")["type"] == "Polygon"


def test_nspd_fetch_handles_http_errors(monkeypatch):
    monkeypatch.setenv("PROPERTY_NSPD_ENABLED", "1")

    class Response:
        status_code = 403

    monkeypatch.setattr(nspd.httpx, "get", lambda *a, **k: Response())
    with pytest.raises(geo.GeoError, match="403"):
        nspd.fetch_contour("23:43:0000001:101")

    def boom(*a, **k):
        raise nspd.httpx.ConnectError("down")

    monkeypatch.setattr(nspd.httpx, "get", boom)
    with pytest.raises(geo.GeoError, match="не отвечает"):
        nspd.fetch_contour("23:43:0000001:101")


# ---- демо-данные и проверки -------------------------------------------------------------------

def test_demo_contours_and_findings(demo):
    land, land2, school, boiler = (obj(demo, k) for k in ("land", "land2", "school", "boiler"))
    assert PropertyObjectContour.objects.filter(object__subsystem=demo).count() == 8

    checks = geo.check_object(land)
    codes = {f["code"] for f in checks["findings"]}
    assert {"area_mismatch", "overlap"} <= codes
    assert checks["overlaps"][0]["object"] == land2
    assert checks["overlaps"][0]["area_m2"] == pytest.approx(1230, rel=0.1)

    assert {f["code"] for f in geo.check_object(boiler)["findings"]} == {"point_outside", "zone"}
    assert geo.check_object(school)["findings"] == []  # здание внутри участка — не наложение
    assert PropertyObjectPoint.objects.get(object=land2)  # точка поставлена по контуру
    assert geo.contains(land2.contour.geometry, float(land2.point.lat), float(land2.point.lng))


def test_scan_geo_fills_queue_idempotently(demo):
    ops.refresh_all(demo)
    items = PropertyOpsQueue.objects.filter(subsystem=demo, kind=PropertyOpsQueue.Kind.GEO_CHECK)
    fingerprints = set(items.values_list("fingerprint", flat=True))
    land, land2, boiler = obj(demo, "land"), obj(demo, "land2"), obj(demo, "boiler")
    flood = PropertyGeoZone.objects.get(subsystem=demo, kind="flood")
    pair = sorted((land.pk, land2.pk))
    assert {f"geo:area_mismatch:{land.pk}", f"geo:point_outside:{boiler.pk}", f"geo:zone:{boiler.pk}:{flood.pk}",
            f"geo:overlap:{pair[0]}:{pair[1]}"} <= fingerprints
    assert items.filter(fingerprint__startswith="geo:overlap").count() == 1  # пара без дублей
    ops.refresh_all(demo)
    assert PropertyOpsQueue.objects.filter(subsystem=demo, kind=PropertyOpsQueue.Kind.GEO_CHECK).count() == len(fingerprints)


def test_save_contour_rejects_wrong_objects(demo):
    shares = PropertyObject.objects.filter(subsystem=demo, kind=PropertyObject.Kind.SHARES).first()
    with pytest.raises(geo.GeoError, match="Контур задаётся"):
        geo.save_contour(shares, rect(45.035, 38.975, 20, 20), source="drawn")


# ---- карта и экраны ---------------------------------------------------------------------------

def test_map_geojson_bbox_layers_and_flags(demo, client, no_2fa):
    login(client, "prop_registry")
    response = client.get(reverse("property-map") + "?format=geojson")
    assert response.status_code == 200
    features = response.json()["features"]
    assert len(features) == 8
    by_id = {f["properties"]["id"]: f["properties"] for f in features}
    assert by_id[obj(demo, "land").pk]["flags"] == ["area_mismatch"]
    assert by_id[obj(demo, "boiler").pk]["flags"] == ["point_outside"]
    assert by_id[obj(demo, "light").pk]["line"] is True

    near = client.get(reverse("property-map") + "?format=geojson&bbox=38.970,45.030,38.980,45.045").json()["features"]
    assert {f["properties"]["id"] for f in near} == {obj(demo, k).pk for k in ("land", "land2", "school", "premise", "light")}
    assert client.get(reverse("property-map") + "?format=geojson&bbox=1,2,3").status_code == 200  # битый bbox — без фильтра

    treasury = client.get(reverse("property-map") + "?format=geojson&layer=treasury").json()["features"]
    assert {f["properties"]["layer"] for f in treasury} == {"treasury"}


def test_map_page_and_card_show_contour_info(demo, client, no_2fa):
    login(client, "prop_registry")
    page = client.get(reverse("property-map"))
    assert page.status_code == 200 and b"map-contours" in page.content
    card = client.get(reverse("property-object-detail", args=[obj(demo, "boiler").pk]))
    assert b'data-action="contour"' in card.content and b'data-geo-finding="point_outside"' in card.content
    shares = PropertyObject.objects.filter(subsystem=demo, kind=PropertyObject.Kind.SHARES).first()
    assert b'data-action="contour"' not in client.get(reverse("property-object-detail", args=[shares.pk])).content


def test_contour_page_save_replace_and_delete(demo, client, no_2fa):
    login(client, "prop_registry")
    shop = obj(demo, "shop")
    url = reverse("property-object-contour", args=[shop.pk])
    assert client.get(url).status_code == 200

    new = rect(45.0645, 38.9950, 20, 10)
    response = client.post(url, {"action": "save", "geometry": json.dumps(new)})
    assert response.status_code == 302
    contour = PropertyObjectContour.objects.get(object=shop)
    assert float(contour.area_m2) == pytest.approx(200, rel=0.02) and contour.source == "drawn"
    log = AuditLog.objects.filter(subsystem=demo, action="property.change").latest("pk")
    assert log.payload["view"] == "property-object-contour" and "geometry" in log.payload["fields"]

    client.post(url, {"action": "save", "geometry": json.dumps({"type": "Polygon", "coordinates": [[[1, 2], [3, 4], [5, 6]]]})})
    assert PropertyObjectContour.objects.get(object=shop).area_m2 == contour.area_m2  # неверный контур не заменил прежний

    from django.core.files.uploadedfile import SimpleUploadedFile

    upload = SimpleUploadedFile("c.geojson", json.dumps(rect(45.0645, 38.9950, 10, 10)).encode(), "application/json")
    client.post(url, {"action": "save", "file": upload})
    assert PropertyObjectContour.objects.get(object=shop).source == "file"

    client.post(url, {"action": "delete"})
    assert not PropertyObjectContour.objects.filter(object=shop).exists()
    assert PropertyObjectPoint.objects.filter(object=shop).exists()


def test_contour_page_permissions_and_audit(demo, client, no_2fa):
    shop = obj(demo, "shop")
    url = reverse("property-object-contour", args=[shop.pk])
    before = PropertyObjectContour.objects.get(object=shop).area_m2

    login(client, "prop_viewer")
    assert client.get(url).status_code == 200
    assert b"contour-save-form" not in client.get(url).content  # просмотр без форм изменения
    assert client.post(url, {"action": "delete"}).status_code == 403
    assert PropertyObjectContour.objects.get(object=shop).area_m2 == before
    assert AuditLog.objects.filter(subsystem=demo, action="property.denied", payload__view="property-object-contour").exists()

    login(client, "prop_holder")
    assert client.get(url).status_code == 403
    assert client.get(reverse("property-map") + "?format=geojson").status_code == 403


def test_contour_of_foreign_subsystem_is_not_reachable(demo, client, no_2fa):
    other = Subsystem.objects.create(code="property-other", name="Другой контур", industry_template="property")
    foreign = PropertyObject.objects.create(subsystem=other, reg_number="X-1", name="Чужой", kind="land",
                                            subsection="1.2", included_at="2020-01-01")
    login(client, "prop_registry")
    assert client.get(reverse("property-object-contour", args=[foreign.pk])).status_code == 404


# ---- линии и зоны -----------------------------------------------------------------------------

def line(*points):
    return {"type": "LineString", "coordinates": [list(p) for p in points]}


def test_line_parse_length_and_rules():
    g = geo.parse_geometry(line((38.975, 45.035), (38.985, 45.035)))
    assert geo.is_line(g) and geo.area_m2(g) == 0
    assert geo.length_m(g) == pytest.approx(785.8, rel=0.01)
    assert not geo.contains(g, 45.035, 38.98)
    assert geo.overlap_area_m2(g, geo.parse_geometry(rect(45.035, 38.98, 50, 50))) == 0
    mid = geo.interior_point(g)
    assert mid[0] == pytest.approx(45.035, abs=1e-6) and mid[1] == pytest.approx(38.98, abs=1e-4)
    with pytest.raises(geo.GeoError, match="смешивать"):
        geo.parse_geometry({"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": line((38.97, 45.03), (38.98, 45.03))},
            {"type": "Feature", "geometry": rect(45.035, 38.975, 30, 30)}]})
    with pytest.raises(geo.GeoError, match="метр|двух"):
        geo.parse_geometry(line((38.975, 45.035), (38.975, 45.035)))


def test_line_length_inside_polygon():
    zone = geo.parse_geometry(rect(45.035, 38.975, 20, 100))
    inside = geo.line_length_inside(geo.parse_geometry(line((38.970, 45.035), (38.980, 45.035))), zone)
    assert inside == pytest.approx(20, abs=1.5)
    outside = geo.line_length_inside(geo.parse_geometry(line((38.970, 45.040), (38.980, 45.040))), zone)
    assert outside == 0


def test_demo_line_contour_and_zones(demo):
    light = obj(demo, "light")
    contour = light.contour
    assert geo.is_line(contour.geometry) and float(contour.area_m2) == 0
    assert float(contour.length_m) == pytest.approx(3180, rel=0.02)
    assert geo.quick_flags(light, contour) == []  # 3180 против 3200 в реестре — в пределах допуска
    hits = geo.zone_hits(light, contour)
    assert [h["zone"].kind for h in hits] == ["protected"]
    assert hits[0]["unit"] == "м" and hits[0]["value"] == pytest.approx(20, abs=1.5)
    assert "zone" in {f["code"] for f in geo.check_object(light)["findings"]}


def test_length_mismatch_flag(demo):
    light = obj(demo, "light")
    light.length_m = 2000
    light.save(update_fields=["length_m"])
    assert "length_mismatch" in geo.quick_flags(light, light.contour)


def test_inactive_zone_is_ignored(demo):
    zone = PropertyGeoZone.objects.get(subsystem=demo, kind="flood")
    assert geo.zone_hits(obj(demo, "boiler"), obj(demo, "boiler").contour)
    zone.is_active = False
    zone.save(update_fields=["is_active"])
    assert geo.zone_hits(obj(demo, "boiler"), obj(demo, "boiler").contour) == []


def test_save_zone_validates(demo):
    with pytest.raises(geo.GeoError):
        geo.save_zone(demo, name="", kind="flood", raw=rect(45.0, 38.9, 50, 50), basis="")
    with pytest.raises(geo.GeoError, match="Polygon|Многоугольник|полигон"):
        geo.save_zone(demo, name="Линия", kind="flood", raw=line((38.97, 45.03), (38.98, 45.03)), basis="")
    zone = geo.save_zone(demo, name="Тест", kind="heritage", raw=rect(45.0, 38.9, 50, 50), basis="Закон")
    assert float(zone.area_m2) == pytest.approx(2500, rel=0.02) and zone.is_active


def test_zones_layer_and_screen(demo, client, no_2fa):
    login(client, "prop_registry")
    data = client.get(reverse("property-map") + "?format=zones").json()
    assert len(data["features"]) == 2
    assert {f["properties"]["kind_code"] for f in data["features"]} == {"protected", "flood"}

    url = reverse("property-geo-zones")
    page = client.get(url)
    assert page.status_code == 200 and b"zone-add-form" in page.content

    new = rect(45.0645, 38.9950, 40, 40)
    response = client.post(url, {"action": "add", "name": "Водоохранная зона", "kind": "protected",
                                 "basis": "ВК РФ ст. 65", "geometry": json.dumps(new)})
    assert response.status_code == 302
    zone = PropertyGeoZone.objects.get(subsystem=demo, name="Водоохранная зона")
    assert f"geo:zone:{obj(demo, 'shop').pk}:{zone.pk}" in set(
        PropertyOpsQueue.objects.filter(subsystem=demo, kind="geo_check").values_list("fingerprint", flat=True))
    assert AuditLog.objects.filter(subsystem=demo, action="property.change", payload__view="property-geo-zones").exists()

    client.post(url, {"action": "toggle", "zone": zone.pk})
    zone.refresh_from_db()
    assert zone.is_active is False
    client.post(url, {"action": "delete", "zone": zone.pk})
    assert not PropertyGeoZone.objects.filter(pk=zone.pk).exists()

    bad = client.post(url, {"action": "add", "name": "", "kind": "flood", "geometry": json.dumps(new)})
    assert bad.status_code in (200, 302)
    assert PropertyGeoZone.objects.filter(subsystem=demo).count() == 2


def test_zones_permissions_and_foreign(demo, client, no_2fa):
    url = reverse("property-geo-zones")
    zone = PropertyGeoZone.objects.filter(subsystem=demo).first()
    login(client, "prop_viewer")
    assert client.get(url).status_code == 200
    assert b"zone-add-form" not in client.get(url).content
    assert client.post(url, {"action": "delete", "zone": zone.pk}).status_code == 403
    assert PropertyGeoZone.objects.filter(pk=zone.pk).exists()
    login(client, "prop_holder")
    assert client.get(url).status_code == 403
    assert client.get(reverse("property-map") + "?format=zones").status_code == 403

    other = Subsystem.objects.create(code="property-other2", name="Другой контур 2", industry_template="property")
    foreign = geo.save_zone(other, name="Чужая", kind="flood", raw=rect(45.0, 38.9, 50, 50), basis="")
    login(client, "prop_registry")
    client.post(url, {"action": "delete", "zone": foreign.pk})
    assert PropertyGeoZone.objects.filter(pk=foreign.pk).exists()


def test_map_downloads_object_and_document(demo, client, no_2fa):
    from django.core.files.base import ContentFile

    from delayu.models_business import DocumentFile
    from delayu.models_property_docs import PropertyDocument

    login(client, "prop_registry")
    land = obj(demo, "land")
    page = client.get(reverse("property-map"))
    assert b'id="map-print"' in page.content and "Скачать GeoJSON".encode() in page.content
    downloaded = client.get(reverse("property-map"), {"format": "geojson", "object": land.pk, "download": "1"})
    assert downloaded.status_code == 200 and "attachment" in downloaded["Content-Disposition"]
    body = downloaded.json()
    assert len(body["features"]) == 1 and body["features"][0]["geometry"]["type"] == "Polygon"
    assert client.get(reverse("property-map"), {"format": "document", "object": land.pk}).status_code == 404

    user = User.objects.get(username="prop_registry")
    stored = DocumentFile.objects.create(
        subsystem=demo, title="Выписка", uploaded_by=user, is_current=True,
        file=ContentFile(b"extract-bytes", name="vypiska.docx"))
    PropertyDocument.objects.create(subsystem=demo, title="Выписка по участку", property_object=land, file=stored)
    doc = client.get(reverse("property-map"), {"format": "document", "object": land.pk})
    assert doc.status_code == 200 and b"extract-bytes" in b"".join(doc.streaming_content)
    features = client.get(reverse("property-map"), {"format": "geojson"}).json()["features"]
    assert next(f for f in features if f["properties"]["id"] == land.pk)["properties"]["document"] is True

    login(client, "prop_holder")
    assert client.get(reverse("property-map"), {"format": "geojson", "object": land.pk}).status_code == 403
    other = Subsystem.objects.create(code="property-other3", name="Чужой", industry_template="property")
    foreign = PropertyObject.objects.create(subsystem=other, reg_number="X-9", name="Чужой", kind="land",
                                            subsection="1.1", included_at="2020-01-01", status="active")
    login(client, "prop_registry")
    assert client.get(reverse("property-map"), {"format": "document", "object": foreign.pk}).status_code == 404


def test_line_contour_via_page(demo, client, no_2fa):
    login(client, "prop_registry")
    light = obj(demo, "light")
    url = reverse("property-object-contour", args=[light.pk])
    page = client.get(url)
    assert page.status_code == 200 and b"contour-draw-line" in page.content and b"data-zone-hit" in page.content
    response = client.post(url, {"action": "save", "geometry": json.dumps(line((38.97, 45.04), (38.98, 45.04)))})
    assert response.status_code == 302
    assert float(PropertyObjectContour.objects.get(object=light).length_m) == pytest.approx(780, rel=0.03)
    # линия для участка — неверный тип контура
    land = obj(demo, "land")
    client.post(reverse("property-object-contour", args=[land.pk]),
                {"action": "save", "geometry": json.dumps(line((38.97, 45.04), (38.98, 45.04)))})
    assert geo.is_line(PropertyObjectContour.objects.get(object=land).geometry) is False

# ---- сверка с НСПД ----------------------------------------------------------------------------

def test_compare_contours_match_shift_and_lines():
    base = geo.parse_geometry(rect(45.035, 38.975, 100, 100))
    same = geo.compare_contours(base, geo.parse_geometry(rect(45.035, 38.975, 100, 100)))
    assert same["match"] and same["iou"] >= 0.95 and same["shift_m"] == 0
    moved = geo.compare_contours(base, geo.parse_geometry(shifted(rect(45.035, 38.975, 100, 100), dx_m=50)))
    assert not moved["match"] and moved["iou"] == pytest.approx(1 / 3, abs=0.06)
    assert moved["shift_m"] == pytest.approx(50, abs=2)
    bigger = geo.compare_contours(base, geo.parse_geometry(rect(45.035, 38.975, 100, 120)))
    assert bigger["area_diff_pct"] == pytest.approx(20, abs=1)
    disjoint = geo.compare_contours(base, geo.parse_geometry(rect(45.06, 38.99, 100, 100)))
    assert disjoint["iou"] == 0 and not disjoint["match"]
    with pytest.raises(geo.GeoError, match="полигонов"):
        geo.compare_contours(base, geo.parse_geometry(line((38.97, 45.03), (38.98, 45.03))))


def test_compare_with_nspd_creates_and_closes_task(demo):
    land = obj(demo, "land")
    fingerprint = nspd.nspd_fingerprint(land)
    far = geo.parse_geometry(shifted(land.contour.geometry, dx_m=80))
    result = nspd.compare_with_nspd(land, theirs=far)
    assert not result["match"]
    item = PropertyOpsQueue.objects.get(subsystem=demo, fingerprint=fingerprint)
    assert item.status == "open" and item.payload["code"] == "nspd" and item.payload["geometry"]["type"] == "Polygon"
    assert PropertyOpsQueue.objects.filter(fingerprint=fingerprint).count() == 1
    nspd.compare_with_nspd(land, theirs=far)  # повтор не плодит задачи
    assert PropertyOpsQueue.objects.filter(fingerprint=fingerprint).count() == 1

    result = nspd.compare_with_nspd(land, theirs=land.contour.geometry)
    assert result["match"]
    item.refresh_from_db()
    assert item.status == "done" and "совпадают" in item.resolution


def test_compare_with_nspd_requires_contour(demo):
    shares = PropertyObject.objects.filter(subsystem=demo, kind=PropertyObject.Kind.SHARES).first()
    with pytest.raises(geo.GeoError, match="Сначала задайте контур"):
        nspd.compare_with_nspd(shares, theirs=geo.parse_geometry(rect(45.035, 38.975, 20, 20)))


def test_nspd_compare_screen_and_accept(demo, client, no_2fa, monkeypatch):
    monkeypatch.setenv("PROPERTY_NSPD_ENABLED", "1")
    land = obj(demo, "land")
    theirs = geo.parse_geometry(shifted(land.contour.geometry, dx_m=70))
    monkeypatch.setattr(nspd, "fetch_contour", lambda cadastral: theirs)
    url = reverse("property-object-contour", args=[land.pk])

    login(client, "prop_registry")
    page = client.get(url)
    assert b"nspd_compare" in page.content and b"data-nspd-mismatch" not in page.content
    old_geometry = land.contour.geometry
    assert client.post(url, {"action": "nspd_compare"}).status_code == 302
    page = client.get(url)
    assert b"data-nspd-mismatch" in page.content and b"contour-nspd" in page.content
    assert PropertyObjectContour.objects.get(object=land).geometry == old_geometry  # сверка контур не меняет

    login(client, "prop_viewer")
    view = client.get(url)
    assert b"data-nspd-mismatch" in view.content and b"nspd_compare" not in view.content  # просмотр без кнопок
    assert client.post(url, {"action": "nspd_compare"}).status_code == 403

    login(client, "prop_registry")
    client.post(url, {"action": "nspd"})
    assert PropertyObjectContour.objects.get(object=land).source == "nspd"
    assert PropertyOpsQueue.objects.get(fingerprint=nspd.nspd_fingerprint(land)).status == "done"
    assert b"data-nspd-mismatch" not in client.get(url).content


def test_nspd_compare_command(demo, monkeypatch, capsys):
    with pytest.raises(Exception, match="не подключён"):
        call_command("property_nspd_compare", delay=0)
    monkeypatch.setenv("PROPERTY_NSPD_ENABLED", "1")
    answers = {}

    def fake(cadastral):
        if cadastral not in answers:
            raise geo.GeoError("НСПД не отвечает")
        return answers[cadastral]

    monkeypatch.setattr(nspd, "fetch_contour", fake)
    land = obj(demo, "land")
    answers[land.cadastral_number] = geo.parse_geometry(shifted(land.contour.geometry, dx_m=90))
    call_command("property_nspd_compare", delay=0, limit=100)
    out = capsys.readouterr().out
    assert "расхождений 1" in out and "ошибок" in out
    assert PropertyOpsQueue.objects.filter(subsystem=demo, fingerprint=nspd.nspd_fingerprint(land), status="open").exists()

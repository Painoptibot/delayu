"""Точки МКД и геообъектов подсистемы УЖВ для карты (Яндекс.Карты / M67)."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from django.conf import settings

from delayu.models_uzhv import MunicipalBuilding
from delayu.services.infra import demo_geocode, geo_objects_for_map


# Центр по умолчанию — Краснодар (демо-данные seed_uzhv)
DEFAULT_CENTER = (45.035, 38.975)
DEFAULT_ZOOM = 12


def _building_color(building: MunicipalBuilding) -> str:
    if building.condition == MunicipalBuilding.Condition.EMERGENCY:
        return "#ff4c51"
    if building.in_resettlement_program or building.condition == MunicipalBuilding.Condition.RENOVATION:
        return "#ff9f43"
    return "#7367f0"


def building_map_point(building: MunicipalBuilding) -> dict | None:
    if not building.has_coordinates or not _in_krasnodar(building.latitude, building.longitude):
        return None
    return {
        "id": building.pk,
        "kind": "building",
        "title": building.address[:120],
        "address": building.address,
        "lat": float(building.latitude),
        "lng": float(building.longitude),
        "color": _building_color(building),
        "modal_url": f"/uzhv/fund/{building.pk}/modal/",
        "detail_url": f"/uzhv/fund/{building.pk}/",
        "contracts_url": "/uzhv/contracts/?address=" + urllib.parse.quote(building.address),
        "badge": building.get_condition_display(),
    }


def buildings_for_map(subsystem, *, limit: int = 2000) -> list[dict]:
    qs = (
        MunicipalBuilding.objects.filter(subsystem=subsystem)
        .exclude(latitude__isnull=True)
        .exclude(longitude__isnull=True)
        .order_by("address")[:limit]
    )
    points = []
    for b in qs:
        pt = building_map_point(b)
        if pt:
            points.append(pt)
    return points


def map_points_for_uzhv(subsystem, *, include_geo_objects: bool = True) -> list[dict]:
    """МКД УЖВ + при наличии — объекты геопортала (M67) той же подсистемы."""
    points = buildings_for_map(subsystem)
    if include_geo_objects:
        for g in geo_objects_for_map(subsystem):
            points.append(
                {
                    "id": g["id"],
                    "kind": "geo",
                    "title": g["title"],
                    "address": g.get("address") or "",
                    "lat": g["lat"],
                    "lng": g["lng"],
                    "color": g.get("color") or "#00cfe8",
                    "layer": g.get("layer") or "",
                    "case_id": g.get("case_id"),
                }
            )
    return points


def map_center_for_points(points: list[dict]) -> tuple[float, float]:
    if not points:
        return DEFAULT_CENTER
    lat = sum(p["lat"] for p in points) / len(points)
    lng = sum(p["lng"] for p in points) / len(points)
    return (lat, lng)


def map_block(buildings, *, geocode_limit: int = 0) -> dict:
    """Точки для встроенной карты раздела. Пустой список оставляет центр Краснодара."""
    if geocode_limit:
        remember_coordinates(buildings, limit=geocode_limit)
    points = []
    seen = set()
    for building in buildings:
        if building.pk in seen:
            continue
        seen.add(building.pk)
        point = building_map_point(building)
        if point:
            points.append(point)
    center = map_center_for_points(points)
    return {
        "map_points": points,
        "map_points_json": json.dumps(points, ensure_ascii=False),
        "map_center_json": json.dumps([center[0], center[1]]),
    }


def remember_coordinates(buildings, *, limit: int = 12) -> int:
    """Сохраняет широту и долготу дома по адресу. Демо-координаты Москвы не записывает."""
    saved = 0
    for building in buildings:
        if saved >= limit:
            break
        if building.has_coordinates:
            continue
        lat, lng = _geocode_local(building.address)
        if lat is None or lng is None:
            continue
        building.latitude = lat
        building.longitude = lng
        building.save(update_fields=["latitude", "longitude"])
        saved += 1
    return saved


def address_map_point(title: str, address: str) -> dict | None:
    lat, lng = _geocode_local(address)
    if lat is None or lng is None:
        return None
    return {
        "id": 0,
        "kind": "address",
        "title": (title or address)[:120],
        "address": address,
        "lat": float(lat),
        "lng": float(lng),
        "color": "#7367f0",
    }


def buildings_for_citizens(citizens, subsystem) -> list:
    """Дома текущей страницы граждан: по договору, иначе по адресу регистрации."""
    from delayu.services.uzhv_address import parse_house_address
    from delayu.services.uzhv_normalize import address_fingerprint, split_registration

    people = list(citizens)
    if not people:
        return []
    ids = [person.pk for person in people]
    found = {
        building.pk: building
        for building in MunicipalBuilding.objects.filter(
            subsystem=subsystem,
            premises__contracts__citizen_id__in=ids,
        ).distinct()
    }
    covered = set(
        MunicipalBuilding.objects.filter(
            subsystem=subsystem,
            premises__contracts__citizen_id__in=ids,
        ).values_list("premises__contracts__citizen_id", flat=True)
    )
    for person in people:
        if person.pk in covered:
            continue
        street, _flats, _rooms, _hint = split_registration(person.reg_address)
        if not street:
            continue
        parsed = parse_house_address(street)
        token = (parsed.name.split() or [""])[-1]
        if not token:
            continue
        key = address_fingerprint(street)
        for building in MunicipalBuilding.objects.filter(
            subsystem=subsystem, address__icontains=token
        ).only(
            "id",
            "address",
            "latitude",
            "longitude",
            "condition",
            "in_resettlement_program",
        ):
            if address_fingerprint(building.address) == key:
                found[building.pk] = MunicipalBuilding.objects.get(pk=building.pk)
                break
    return list(found.values())


def citizen_map_block(citizen) -> dict:
    buildings = list(
        MunicipalBuilding.objects.filter(
            subsystem_id=citizen.subsystem_id,
            premises__contracts__citizen_id=citizen.pk,
        ).distinct()
    )
    if not buildings and (citizen.reg_address or "").strip():
        from delayu.services.uzhv_address import parse_house_address
        from delayu.services.uzhv_normalize import address_fingerprint, split_registration

        street, _flats, _rooms, _hint = split_registration(citizen.reg_address)
        parsed = parse_house_address(street)
        token = (parsed.name.split() or [""])[-1]
        key = address_fingerprint(street) if street else None
        if token and key:
            for building in MunicipalBuilding.objects.filter(
                subsystem_id=citizen.subsystem_id,
                address__icontains=token,
            ).only(
                "id",
                "address",
                "latitude",
                "longitude",
                "condition",
                "in_resettlement_program",
            ):
                if address_fingerprint(building.address) == key:
                    buildings = [MunicipalBuilding.objects.get(pk=building.pk)]
                    break
    block = map_block(buildings, geocode_limit=0)
    if block["map_points"]:
        return block
    point = address_map_point(citizen.reg_address or "Адрес регистрации", citizen.reg_address)
    points = [point] if point else []
    center = map_center_for_points(points)
    return {
        "map_points": points,
        "map_points_json": json.dumps(points, ensure_ascii=False),
        "map_center_json": json.dumps([center[0], center[1]]),
    }


def _geocode_local(address: str):
    text = " ".join(str(address or "").split())
    if not text:
        return None, None
    from delayu.services.dadata import geocode_from_address, is_configured
    from delayu.services.uzhv_address import parse_house_address
    from delayu.services.uzhv_normalize import split_registration

    if not is_configured():
        return None, None
    street, _flats, _rooms, _hint = split_registration(text)
    parsed = parse_house_address(street or text)
    parsed.district = ""
    shown = parsed.display() if parsed.name and parsed.house else (street or text)
    query = shown if "краснодар" in shown.lower() else f"Краснодар, {shown}"
    lat, lng = geocode_from_address(query)
    if lat is None or lng is None or not _in_krasnodar(lat, lng):
        return None, None
    return lat, lng


def _in_krasnodar(lat, lng) -> bool:
    """Город Краснодар и ближайшие посёлки округа. Берег (Новороссийск) сюда не входит."""
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return False
    return 44.90 <= lat_f <= 45.25 and 38.75 <= lng_f <= 39.25


def locate_address(address: str) -> tuple[Decimal, Decimal] | None:
    """Координаты адреса без демо-подстановки. Вне Краснодара точка не принимается."""
    address = (address or "").strip()
    if not address:
        return None

    from delayu.services.dadata import geocode_from_address, is_configured

    lat = lng = None
    if is_configured():
        lat, lng = geocode_from_address(address)
    if (lat is None or lng is None) and getattr(settings, "YANDEX_MAPS_API_KEY", ""):
        found = _yandex_point(address)
        if found:
            lat, lng = found
    if lat is None or lng is None or not _in_krasnodar(lat, lng):
        return None
    return Decimal(str(lat)), Decimal(str(lng))


def _yandex_point(address: str) -> tuple[Decimal, Decimal] | None:
    api_key = getattr(settings, "YANDEX_MAPS_API_KEY", "")
    if not api_key:
        return None
    params = urllib.parse.urlencode(
        {"apikey": api_key, "format": "json", "geocode": address, "results": 1}
    )
    url = f"https://geocode-maps.yandex.ru/1.x/?{params}"
    try:
        with urllib.request.urlopen(url, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        members = (
            data.get("response", {})
            .get("GeoObjectCollection", {})
            .get("featureMember", [])
        )
        if not members:
            return None
        pos = members[0]["GeoObject"]["Point"]["pos"]
        lng_s, lat_s = pos.split()
        return Decimal(lat_s), Decimal(lng_s)
    except (urllib.error.URLError, KeyError, ValueError, json.JSONDecodeError):
        return None


def geocode_address(address: str) -> tuple[Decimal, Decimal]:
    """
    Геокодирование: DaData (geo_lat/lon) → Яндекс HTTP Геокодер → демо (M67).
    """
    address = (address or "").strip()
    if not address:
        return demo_geocode("")

    from delayu.services.dadata import geocode_from_address, is_configured

    if is_configured():
        lat, lng = geocode_from_address(address)
        if lat is not None and lng is not None:
            return lat, lng

    api_key = getattr(settings, "YANDEX_MAPS_API_KEY", "")
    if not api_key:
        return demo_geocode(address)

    params = urllib.parse.urlencode(
        {
            "apikey": api_key,
            "format": "json",
            "geocode": address,
            "results": 1,
        }
    )
    url = f"https://geocode-maps.yandex.ru/1.x/?{params}"
    try:
        with urllib.request.urlopen(url, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        members = (
            data.get("response", {})
            .get("GeoObjectCollection", {})
            .get("featureMember", [])
        )
        if not members:
            return demo_geocode(address)
        pos = members[0]["GeoObject"]["Point"]["pos"]
        lng_s, lat_s = pos.split()
        return Decimal(lat_s), Decimal(lng_s)
    except (urllib.error.URLError, KeyError, ValueError, json.JSONDecodeError):
        return demo_geocode(address)

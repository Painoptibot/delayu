"""Контур участка или здания по кадастровому номеру из НСПД (поиск по открытому API геопортала).

Включается переменной окружения PROPERTY_NSPD_ENABLED=1. В промышленной эксплуатации обмен идёт по соглашению
с Роскадастром (OAuth2-клиент, адрес шлюза), а адрес и параметры задаются PROPERTY_NSPD_URL. Запросы последовательные:
открытый эндпоинт рвёт параллельные соединения и блокирует «роботов».
"""

from __future__ import annotations

import os
from urllib.parse import quote

import httpx

from delayu.services.property_geo import (
    NSPD_IOU_MIN,
    GeoError,
    compare_contours,
    parse_geometry,
)

DEFAULT_URL = "https://nspd.gov.ru/api/geoportal/v2/search/geoportal?thematicSearchId=1&query={}"
TIMEOUT = 12.0
NSPD_IOU_MIN_PCT = round(NSPD_IOU_MIN * 100)


def enabled() -> bool:
    return os.getenv("PROPERTY_NSPD_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _features(payload) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    holder = data if isinstance(data, dict) else payload
    features = holder.get("features")
    return [f for f in features if isinstance(f, dict)] if isinstance(features, list) else []


def _cadastral_of(feature: dict) -> str:
    props = feature.get("properties") or {}
    options = props.get("options") if isinstance(props.get("options"), dict) else {}
    for source in (options, props):
        for key in ("cad_num", "cad_number", "cadastral_number", "cadNum"):
            if source.get(key):
                return str(source[key]).strip()
    return ""


def pick_geometry(payload, cadastral: str) -> dict:
    """Геометрия объекта, чей кадастровый номер совпал; иначе GeoError. Результат — уже проверенный контур."""
    cadastral = cadastral.strip()
    for feature in _features(payload):
        if _cadastral_of(feature) == cadastral and feature.get("geometry"):
            return parse_geometry({"type": "Feature", "geometry": feature["geometry"]})
    raise GeoError("В НСПД не найден контур с таким кадастровым номером")


def fetch_contour(cadastral: str) -> dict:
    if not enabled():
        raise GeoError("Обмен с НСПД не подключён в этом контуре")
    cadastral = (cadastral or "").strip()
    if not cadastral:
        raise GeoError("У объекта нет кадастрового номера")
    template = os.getenv("PROPERTY_NSPD_URL", "").strip() or DEFAULT_URL
    url = template.format(quote(cadastral, safe=""))
    try:
        response = httpx.get(url, timeout=TIMEOUT, follow_redirects=True, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise GeoError("НСПД не отвечает. Повторите запрос позже или загрузите контур файлом") from exc
    if response.status_code != 200:
        raise GeoError(f"НСПД вернул ошибку {response.status_code}. Повторите запрос позже")
    try:
        payload = response.json()
    except ValueError as exc:
        raise GeoError("НСПД вернул ответ в неизвестном формате") from exc
    return pick_geometry(payload, cadastral)

def nspd_fingerprint(obj) -> str:
    return f"geo:nspd:{obj.pk}"


def compare_with_nspd(obj, *, theirs: dict | None = None, user=None) -> dict:
    """Сверяет контур объекта с границами НСПД. Расхождение — задача в очереди (с границами НСПД в данных задачи
    для показа на карте); совпадение закрывает прежнюю задачу. Контур объекта не меняется."""
    from django.urls import reverse

    from delayu.models_property_ops import PropertyOpsQueue
    from delayu.services import property_ops as ops

    contour = getattr(obj, "contour", None)
    if contour is None:
        raise GeoError("Сначала задайте контур объекта: сверять нечего")
    theirs = theirs if theirs is not None else fetch_contour(obj.cadastral_number)
    result = compare_contours(contour.geometry, theirs)
    fingerprint = nspd_fingerprint(obj)
    if result["match"]:
        for item in PropertyOpsQueue.objects.filter(subsystem=obj.subsystem, fingerprint=fingerprint,
                                                    status__in=(PropertyOpsQueue.Status.OPEN, PropertyOpsQueue.Status.IN_PROGRESS)):
            ops.resolve(item, user=user, resolution="Границы совпадают с НСПД при повторной сверке")
    else:
        ops.upsert_item(
            obj.subsystem, PropertyOpsQueue.Kind.GEO_CHECK, fingerprint,
            title=f"Границы расходятся с НСПД: {obj.reg_number}",
            body=(f"Совпадение {result['iou'] * 100:.0f} % (порог {NSPD_IOU_MIN_PCT} %), сдвиг центров около {result['shift_m']:g} м, "
                  f"площадь по НСПД {result['area_theirs']:g} кв. м против {result['area_ours']:g} кв. м по контуру. "
                  "Сверьте границы с выпиской ЕГРН и обмерами."),
            url=reverse("property-object-contour", args=[obj.pk]), object=obj,
            priority=PropertyOpsQueue.Priority.NORMAL,
            payload={"code": "nspd", **result, "geometry": theirs},
        )
    return result

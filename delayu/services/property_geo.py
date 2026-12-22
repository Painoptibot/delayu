"""Геометрия объектов реестра: контуры GeoJSON, площадь, попадание точки, наложения. Без внешних библиотек.

Координаты хранятся в EPSG:4326 как [долгота, широта] (GeoJSON). Расчёты ведутся в локальной
равнопромежуточной проекции вокруг объекта — для участков и зданий погрешность ничтожна.
"""

from __future__ import annotations

import json
import math
from decimal import Decimal

from django.db import transaction
from django.urls import reverse

from delayu.models_property import (
    PropertyGeoZone,
    PropertyObject,
    PropertyObjectContour,
    PropertyObjectPoint,
)
from delayu.services import property_map as pmap

EARTH_R = 6371008.8
MERCATOR_R = 6378137.0  # EPSG:3857
MAX_POLYGONS = 50
MAX_VERTICES = 20000
SELF_CHECK_LIMIT = 800
AREA_TOLERANCE = 0.10  # допустимое расхождение площади участка с реестром
MIN_OVERLAP_M2 = 1.0
NSPD_IOU_MIN = 0.90  # границы считаются совпадающими, если пересечение составляет не менее 90 % объединения
GEO_KINDS = (PropertyObject.Kind.LAND, PropertyObject.Kind.BUILDING, PropertyObject.Kind.STRUCTURE,
             PropertyObject.Kind.PREMISE, PropertyObject.Kind.PARKING)
# Наложение недопустимо только внутри класса: участок с участком, здание с сооружением. Помещения лежат в зданиях.
OVERLAP_CLASSES = {
    PropertyObject.Kind.LAND: "land",
    PropertyObject.Kind.BUILDING: "building",
    PropertyObject.Kind.STRUCTURE: "building",
}


class GeoError(ValueError):
    pass


# ---- разбор и проверка GeoJSON ------------------------------------------------------------------

def _mercator_to_lonlat(x: float, y: float) -> tuple[float, float]:
    lon = x / MERCATOR_R * 180 / math.pi
    lat = (2 * math.atan(math.exp(y / MERCATOR_R)) - math.pi / 2) * 180 / math.pi
    return lon, lat


def _in_bounds(lng: float, lat: float) -> bool:
    (lat0, lng0), (lat1, lng1) = [[float(v) for v in corner] for corner in pmap.BOUNDS]
    return lat0 <= lat <= lat1 and lng0 <= lng <= lng1


def _ring(raw) -> list[list[float]]:
    if not isinstance(raw, list) or len(raw) < 3:
        raise GeoError("Контур должен содержать не менее трёх вершин")
    pairs = []
    for pt in raw:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            raise GeoError("Вершина контура задана неверно")
        try:
            pairs.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError) as exc:
            raise GeoError("Координата вершины не число") from exc
    if any(abs(x) > 1000 or abs(y) > 1000 for x, y in pairs):  # веб-меркатор из выгрузки НСПД
        pairs = [_mercator_to_lonlat(x, y) for x, y in pairs]
    ring = [[round(x, 6), round(y, 6)] for x, y in pairs]
    if ring[0] != ring[-1]:
        ring.append(list(ring[0]))
    if len(ring) < 4:
        raise GeoError("Контур должен содержать не менее трёх различных вершин")
    for x, y in ring:
        if not _in_bounds(x, y):
            if _in_bounds(y, x):
                raise GeoError("Широта и долгота перепутаны местами: GeoJSON хранит порядок «долгота, широта»")
            raise GeoError("Вершина вне границ муниципального образования")
    return ring


def _line(raw) -> list[list[float]]:
    if not isinstance(raw, list) or len(raw) < 2:
        raise GeoError("Линия должна содержать не менее двух вершин")
    pairs = []
    for pt in raw:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            raise GeoError("Вершина линии задана неверно")
        try:
            pairs.append((float(pt[0]), float(pt[1])))
        except (TypeError, ValueError) as exc:
            raise GeoError("Координата вершины не число") from exc
    if any(abs(x) > 1000 or abs(y) > 1000 for x, y in pairs):
        pairs = [_mercator_to_lonlat(x, y) for x, y in pairs]
    line: list[list[float]] = []
    for x, y in pairs:
        point = [round(x, 6), round(y, 6)]
        if not _in_bounds(*point):
            if _in_bounds(point[1], point[0]):
                raise GeoError("Широта и долгота перепутаны местами: GeoJSON хранит порядок «долгота, широта»")
            raise GeoError("Вершина вне границ муниципального образования")
        if not line or line[-1] != point:
            line.append(point)
    if len(line) < 2:
        raise GeoError("Линия должна содержать не менее двух различных вершин")
    return line


def _shapes(node) -> list[tuple[str, list]]:
    """Плоский список фигур: («polygon», кольца) и («line», вершины)."""
    if not isinstance(node, dict):
        raise GeoError("Ожидается объект GeoJSON")
    kind = node.get("type")
    if kind == "Feature":
        return _shapes(node.get("geometry"))
    if kind == "FeatureCollection":
        result = []
        for feature in node.get("features") or []:
            result += _shapes(feature)
        return result
    if kind == "Polygon":
        return [("polygon", [_ring(r) for r in node.get("coordinates") or []])]
    if kind == "MultiPolygon":
        return [("polygon", [_ring(r) for r in poly]) for poly in node.get("coordinates") or []]
    if kind == "LineString":
        return [("line", _line(node.get("coordinates")))]
    if kind == "MultiLineString":
        return [("line", _line(c)) for c in node.get("coordinates") or []]
    raise GeoError("Поддерживаются Polygon, MultiPolygon, LineString и MultiLineString")


def _seg_cross(a, b, c, d) -> bool:
    """Строгое пересечение отрезков ab и cd (касание и общие вершины не считаются)."""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-18 else (1 if v > 0 else -1)

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0


def _ring_self_intersects(ring) -> bool:
    n = len(ring) - 1
    if n > SELF_CHECK_LIMIT:
        return False
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _seg_cross(ring[i], ring[i + 1], ring[j], ring[j + 1]):
                return True
    return False


def parse_geometry(raw) -> dict:
    """GeoJSON (строка или словарь) → нормализованные Polygon/MultiPolygon. Ошибки — GeoError с понятным текстом."""
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise GeoError("Не удалось прочитать GeoJSON") from exc
    shapes = _shapes(raw)
    if not shapes:
        raise GeoError("В файле нет фигур")
    if {kind for kind, _ in shapes} == {"polygon", "line"}:
        raise GeoError("Нельзя смешивать полигоны и линии в одном контуре")
    if shapes[0][0] == "line":
        return _line_geometry([coords for _, coords in shapes])
    polygons = [coords for _, coords in shapes]
    if not polygons:
        raise GeoError("В файле нет полигонов")
    if len(polygons) > MAX_POLYGONS:
        raise GeoError(f"Слишком много частей контура (не более {MAX_POLYGONS})")
    if sum(len(r) for poly in polygons for r in poly) > MAX_VERTICES:
        raise GeoError("Слишком много вершин в контуре")
    for poly in polygons:
        if not poly:
            raise GeoError("Пустой полигон")
        for ring in poly:
            if _ring_self_intersects(ring):
                raise GeoError("Контур самопересекается — исправьте границы")
    geometry = ({"type": "Polygon", "coordinates": polygons[0]} if len(polygons) == 1
                else {"type": "MultiPolygon", "coordinates": polygons})
    if area_m2(geometry) < 1:
        raise GeoError("Площадь контура меньше одного квадратного метра")
    return geometry


def _line_geometry(lines: list) -> dict:
    if len(lines) > MAX_POLYGONS:
        raise GeoError(f"Слишком много частей трассы (не более {MAX_POLYGONS})")
    if sum(len(line) for line in lines) > MAX_VERTICES:
        raise GeoError("Слишком много вершин в трассе")
    geometry = ({"type": "LineString", "coordinates": lines[0]} if len(lines) == 1
                else {"type": "MultiLineString", "coordinates": lines})
    if length_m(geometry) < 1:
        raise GeoError("Длина линии меньше одного метра")
    return geometry


# ---- метрика ------------------------------------------------------------------------------------

def is_line(geometry: dict) -> bool:
    return geometry["type"] in ("LineString", "MultiLineString")


def lines_of(geometry: dict) -> list:
    return [geometry["coordinates"]] if geometry["type"] == "LineString" else geometry["coordinates"]


def polygons_of(geometry: dict) -> list:
    return [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]


def bbox(geometry: dict) -> tuple[float, float, float, float]:
    """(min_lat, min_lng, max_lat, max_lng)."""
    if is_line(geometry):
        xs = [x for line in lines_of(geometry) for x, _ in line]
        ys = [y for line in lines_of(geometry) for _, y in line]
    else:
        xs = [x for poly in polygons_of(geometry) for x, _ in poly[0]]
        ys = [y for poly in polygons_of(geometry) for _, y in poly[0]]
    return min(ys), min(xs), max(ys), max(xs)


def _segment_m(a, b) -> float:
    k = math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot((b[0] - a[0]) * k, b[1] - a[1]) * math.radians(1) * EARTH_R


def length_m(geometry: dict) -> float:
    """Длина линии в метрах; для полигонов 0."""
    if not is_line(geometry):
        return 0.0
    return sum(_segment_m(line[i], line[i + 1]) for line in lines_of(geometry) for i in range(len(line) - 1))


def line_length_inside(line_geometry: dict, area_geometry: dict, step_m: float = 1.0) -> float:
    """Длина части линии внутри полигона (дискретизация шагом step_m, но не более 6000 отсчётов на линию)."""
    step_m = max(step_m, length_m(line_geometry) / 6000)
    total = 0.0
    for line in lines_of(line_geometry):
        for i in range(len(line) - 1):
            a, b = line[i], line[i + 1]
            seg = _segment_m(a, b)
            n = max(1, math.ceil(seg / step_m))
            for j in range(n):
                t = (j + 0.5) / n
                if contains(area_geometry, a[1] + (b[1] - a[1]) * t, a[0] + (b[0] - a[0]) * t):
                    total += seg / n
    return total


def _project(ring, lat0: float, lng0: float):
    k = math.cos(math.radians(lat0))
    return [((x - lng0) * math.radians(1) * EARTH_R * k, (y - lat0) * math.radians(1) * EARTH_R) for x, y in ring]


def _signed_area(pts) -> float:
    return sum(pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1] for i in range(len(pts) - 1)) / 2


def area_m2(geometry: dict) -> float:
    if is_line(geometry):
        return 0.0
    min_lat, min_lng, max_lat, max_lng = bbox(geometry)
    lat0, lng0 = (min_lat + max_lat) / 2, (min_lng + max_lng) / 2
    total = 0.0
    for poly in polygons_of(geometry):
        outer = abs(_signed_area(_project(poly[0], lat0, lng0)))
        holes = sum(abs(_signed_area(_project(h, lat0, lng0))) for h in poly[1:])
        total += max(outer - holes, 0.0)
    return total


def contains(geometry: dict, lat: float, lng: float) -> bool:
    """Точка внутри контура (с учётом дыр); линия площади не имеет."""
    if is_line(geometry):
        return False

    def inside(ring) -> bool:
        res = False
        for i in range(len(ring) - 1):
            (x1, y1), (x2, y2) = ring[i], ring[i + 1]
            if (y1 > lat) != (y2 > lat) and lng < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                res = not res
        return res

    return any(inside(poly[0]) and not any(inside(h) for h in poly[1:]) for poly in polygons_of(geometry))


def interior_point(geometry: dict) -> tuple[float, float]:
    """Точка гарантированно внутри контура: центр тяжести, а для вогнутых — середина длиннейшей хорды.
    Для линии — точка на середине длиннейшей части."""
    if is_line(geometry):
        line = max(lines_of(geometry), key=lambda ln: length_m({"type": "LineString", "coordinates": ln}))
        half, walked = length_m({"type": "LineString", "coordinates": line}) / 2, 0.0
        for i in range(len(line) - 1):
            seg = _segment_m(line[i], line[i + 1])
            if walked + seg >= half and seg > 0:
                t = (half - walked) / seg
                a, b = line[i], line[i + 1]
                return a[1] + (b[1] - a[1]) * t, a[0] + (b[0] - a[0]) * t
            walked += seg
        return line[-1][1], line[-1][0]
    poly = max(polygons_of(geometry), key=lambda p: abs(_signed_area(p[0])))
    ring = poly[0]
    min_lat, min_lng, max_lat, max_lng = bbox({"type": "Polygon", "coordinates": [ring]})
    lat0, lng0 = (min_lat + max_lat) / 2, (min_lng + max_lng) / 2
    pts = _project(ring, lat0, lng0)
    area2 = sum(pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1] for i in range(len(pts) - 1))
    if abs(area2) > 1e-9:
        cx = sum((pts[i][0] + pts[i + 1][0]) * (pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1])
                 for i in range(len(pts) - 1)) / (3 * area2)
        cy = sum((pts[i][1] + pts[i + 1][1]) * (pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1])
                 for i in range(len(pts) - 1)) / (3 * area2)
        k = math.cos(math.radians(lat0))
        lat = lat0 + math.degrees(cy / EARTH_R)
        lng = lng0 + math.degrees(cx / (EARTH_R * k))
        if contains(geometry, lat, lng):
            return lat, lng
    best = None
    steps = 7
    for s in range(1, steps + 1):
        lat = min_lat + (max_lat - min_lat) * s / (steps + 1)
        xs = []
        for i in range(len(ring) - 1):
            (x1, y1), (x2, y2) = ring[i], ring[i + 1]
            if (y1 > lat) != (y2 > lat):
                xs.append((x2 - x1) * (lat - y1) / (y2 - y1) + x1)
        xs.sort()
        for a, b in zip(xs[0::2], xs[1::2]):
            if best is None or b - a > best[0]:
                best = (b - a, lat, (a + b) / 2)
    if best and contains(geometry, best[1], best[2]):
        return best[1], best[2]
    return (min_lat + max_lat) / 2, (min_lng + max_lng) / 2


def _boxes_touch(a, b) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def overlap_area_m2(a: dict, b: dict, grid: int = 70) -> float:
    """Приблизительная площадь наложения (выборка по сетке); 0 — контуры не накладываются."""
    if is_line(a) or is_line(b):
        return 0.0
    ba, bb = bbox(a), bbox(b)
    if not _boxes_touch(ba, bb):
        return 0.0
    # Существенное пересечение границ либо вложенность. Касание по общей границе наложением не считается.
    crossing = any(
        _seg_cross(p[i], p[i + 1], q[j], q[j + 1])
        for pa in polygons_of(a) for p in pa[:1] for pb in polygons_of(b) for q in pb[:1]
        for i in range(len(p) - 1) for j in range(len(q) - 1)
    )
    ia, ib = interior_point(a), interior_point(b)
    nested = contains(b, *ia) or contains(a, *ib)
    if not (crossing or nested):
        return 0.0
    lo_lat, lo_lng = max(ba[0], bb[0]), max(ba[1], bb[1])
    hi_lat, hi_lng = min(ba[2], bb[2]), min(ba[3], bb[3])
    hits = 0
    for i in range(grid):
        lat = lo_lat + (hi_lat - lo_lat) * (i + 0.5) / grid
        for j in range(grid):
            lng = lo_lng + (hi_lng - lo_lng) * (j + 0.5) / grid
            if contains(a, lat, lng) and contains(b, lat, lng):
                hits += 1
    cell = (hi_lat - lo_lat) * math.radians(1) * EARTH_R * (hi_lng - lo_lng) * math.radians(1) * EARTH_R \
        * math.cos(math.radians((lo_lat + hi_lat) / 2)) / (grid * grid)
    return hits * cell


# ---- хранение -----------------------------------------------------------------------------------

@transaction.atomic
def save_contour(obj: PropertyObject, raw, *, source: str, user=None) -> PropertyObjectContour:
    """Сохраняет контур. Точка объекта, если её нет, ставится во внутреннюю точку контура."""
    if not obj.subsection.startswith("1.") or obj.kind not in GEO_KINDS:
        raise GeoError("Контур задаётся для земельных участков, зданий, сооружений и помещений")
    if obj.status != PropertyObject.Status.ACTIVE:
        raise GeoError("Объект исключён из реестра")
    if source not in PropertyObjectContour.Source.values:
        source = PropertyObjectContour.Source.DRAWN
    geometry = parse_geometry(raw)
    if is_line(geometry) and obj.kind != PropertyObject.Kind.STRUCTURE:
        raise GeoError("Линией (трассой) задаётся только контур сооружения; для участков и зданий нужен полигон")
    min_lat, min_lng, max_lat, max_lng = bbox(geometry)
    lat, lng = interior_point(geometry)
    contour, _ = PropertyObjectContour.objects.update_or_create(
        object=obj,
        defaults={
            "geometry": geometry, "source": source,
            "area_m2": Decimal(str(round(area_m2(geometry), 1))),
            "length_m": Decimal(str(round(length_m(geometry), 1))),
            "center_lat": lat, "center_lng": lng,
            "min_lat": min_lat, "min_lng": min_lng, "max_lat": max_lat, "max_lng": max_lng,
            "author": user if getattr(user, "is_authenticated", False) else None,
        },
    )
    if not PropertyObjectPoint.objects.filter(object=obj).exists():
        pmap.save_point(obj, lat, lng, source=PropertyObjectPoint.Source.IMPORT, user=user)
    return contour


def delete_contour(obj: PropertyObject) -> bool:
    deleted, _ = PropertyObjectContour.objects.filter(object=obj).delete()
    return bool(deleted)


# ---- проверки -----------------------------------------------------------------------------------

def _class_of(obj) -> str | None:
    return OVERLAP_CLASSES.get(obj.kind)


def compare_contours(ours: dict, theirs: dict, grid: int = 100) -> dict:
    """Сравнение двух полигональных контуров: площади, пересечение, IoU, сдвиг центров, вердикт."""
    if is_line(ours) or is_line(theirs):
        raise GeoError("Сверка границ выполняется только для полигонов")
    a, b = area_m2(ours), area_m2(theirs)
    inter = min(overlap_area_m2(ours, theirs, grid), a, b)
    union = a + b - inter
    iou = inter / union if union > 0 else 0.0
    ba, bb = bbox(ours), bbox(theirs)
    shift = _segment_m([(ba[1] + ba[3]) / 2, (ba[0] + ba[2]) / 2], [(bb[1] + bb[3]) / 2, (bb[0] + bb[2]) / 2])
    return {
        "area_ours": round(a, 1), "area_theirs": round(b, 1), "overlap_m2": round(inter, 1),
        "iou": round(iou, 3), "shift_m": round(shift, 1),
        "area_diff_pct": round((b - a) / a * 100, 1) if a > 0 else 0.0,
        "match": iou >= NSPD_IOU_MIN,
    }


def quick_flags(obj: PropertyObject, contour: PropertyObjectContour, point=None) -> list[str]:
    """Дешёвые проверки для карты: точка вне контура, расхождение площади участка и длины трассы."""
    flags = []
    point = point if point is not None else getattr(obj, "point", None)
    if is_line(contour.geometry):
        registry = float(obj.length_m) if getattr(obj, "length_m", None) else 0.0
        if registry > 0 and abs(float(contour.length_m) - registry) / registry > AREA_TOLERANCE:
            flags.append("length_mismatch")
        return flags
    if point is not None and not contains(contour.geometry, float(point.lat), float(point.lng)):
        flags.append("point_outside")
    if obj.kind == PropertyObject.Kind.LAND and obj.area:
        registry = float(obj.area)
        if registry > 0 and abs(float(contour.area_m2) - registry) / registry > AREA_TOLERANCE:
            flags.append("area_mismatch")
    return flags


def overlaps(obj: PropertyObject, contour: PropertyObjectContour) -> list[dict]:
    """Контуры активных объектов того же класса, налагающиеся на контур объекта."""
    cls = _class_of(obj)
    if cls is None or is_line(contour.geometry):
        return []
    kinds = [k for k, c in OVERLAP_CLASSES.items() if c == cls]
    qs = (PropertyObjectContour.objects.filter(
        object__subsystem_id=obj.subsystem_id, object__status=PropertyObject.Status.ACTIVE, object__kind__in=kinds)
        .exclude(object=obj).exclude(max_lat__lt=contour.min_lat).exclude(min_lat__gt=contour.max_lat)
        .exclude(max_lng__lt=contour.min_lng).exclude(min_lng__gt=contour.max_lng).select_related("object"))
    result = []
    for other in qs:
        square = overlap_area_m2(contour.geometry, other.geometry)
        if square >= MIN_OVERLAP_M2:
            result.append({"object": other.object, "area_m2": round(square, 1)})
    return sorted(result, key=lambda r: -r["area_m2"])


FLAG_TEXT = {
    "point_outside": "Точка объекта лежит вне его контура — проверьте адрес и привязку.",
    "area_mismatch": "Площадь по контуру расходится с реестром более чем на 10 %.",
    "length_mismatch": "Длина по трассе расходится с реестром более чем на 10 %.",
}
FLAG_TITLE = {
    "point_outside": "Точка вне контура",
    "area_mismatch": "Площадь расходится с реестром",
    "length_mismatch": "Длина расходится с реестром",
}


def zone_hits(obj: PropertyObject, contour: PropertyObjectContour) -> list[dict]:
    """Зоны с особыми условиями, в которые попадает объект: площадь наложения (кв. м) или длина трассы внутри (м)."""
    zones = (PropertyGeoZone.objects.filter(subsystem_id=obj.subsystem_id, is_active=True)
             .exclude(max_lat__lt=contour.min_lat).exclude(min_lat__gt=contour.max_lat)
             .exclude(max_lng__lt=contour.min_lng).exclude(min_lng__gt=contour.max_lng))
    line = is_line(contour.geometry)
    result = []
    for zone in zones:
        if line:
            value, unit = line_length_inside(contour.geometry, zone.geometry), "м"
        else:
            value, unit = overlap_area_m2(contour.geometry, zone.geometry), "кв. м"
        if value >= MIN_OVERLAP_M2:
            result.append({"zone": zone, "value": round(value, 1), "unit": unit})
    return sorted(result, key=lambda r: -r["value"])


def check_object(obj: PropertyObject) -> dict:
    """Результат проверок для карточки объекта; None-контур — проверок нет."""
    contour = getattr(obj, "contour", None)
    if contour is None:
        return {"contour": None, "findings": [], "overlaps": [], "zones": []}
    findings = [{"code": code, "text": FLAG_TEXT[code]} for code in quick_flags(obj, contour)]
    over = overlaps(obj, contour)
    if over:
        names = ", ".join(f"{r['object'].reg_number} (≈{r['area_m2']:g} кв. м)" for r in over[:3])
        findings.append({"code": "overlap", "text": f"Контур налагается на другие объекты: {names}."})
    zones = zone_hits(obj, contour)
    if zones:
        names = "; ".join(f"{h['zone'].name} (≈{h['value']:g} {h['unit']})" for h in zones[:3])
        findings.append({"code": "zone", "text": f"Объект попадает в зоны с особыми условиями: {names}."})
    return {"contour": contour, "findings": findings, "overlaps": over, "zones": zones}


def scan_geo(subsystem) -> int:
    """Пространственные проверки по всем контурам; задачи попадают в операционную очередь."""
    from delayu.models_property_ops import PropertyOpsQueue
    from delayu.services import property_ops as ops

    count, seen_pairs = 0, set()
    contours = (PropertyObjectContour.objects.filter(object__subsystem=subsystem, object__status=PropertyObject.Status.ACTIVE)
                .select_related("object", "object__point"))
    for contour in contours:
        obj = contour.object
        link = reverse("property-object-detail", args=[obj.pk])
        for code in quick_flags(obj, contour):
            ops.upsert_item(
                subsystem, PropertyOpsQueue.Kind.GEO_CHECK, f"geo:{code}:{obj.pk}",
                title=f"{FLAG_TITLE[code]}: {obj.reg_number}",
                body=FLAG_TEXT[code], url=link, object=obj, priority=PropertyOpsQueue.Priority.NORMAL,
                payload={"code": code, "area_geo": float(contour.area_m2), "length_geo": float(contour.length_m)},
            )
            count += 1
        for item in overlaps(obj, contour):
            other = item["object"]
            pair = tuple(sorted((obj.pk, other.pk)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            ops.upsert_item(
                subsystem, PropertyOpsQueue.Kind.GEO_CHECK, f"geo:overlap:{pair[0]}:{pair[1]}",
                title=f"Наложение контуров: {obj.reg_number} и {other.reg_number}",
                body=f"Площадь наложения около {item['area_m2']:g} кв. м. Проверьте границы по данным ЕГРН и обмеров.",
                url=link, object=obj, priority=PropertyOpsQueue.Priority.HIGH,
                payload={"code": "overlap", "other": other.pk, "area_m2": item["area_m2"]},
            )
            count += 1
        for hit in zone_hits(obj, contour):
            zone = hit["zone"]
            ops.upsert_item(
                subsystem, PropertyOpsQueue.Kind.GEO_CHECK, f"geo:zone:{obj.pk}:{zone.pk}",
                title=f"Объект в зоне «{zone.name}»: {obj.reg_number}",
                body=(f"{zone.get_kind_display()}. Пересечение около {hit['value']:g} {hit['unit']}. "
                      f"{('Основание: ' + zone.basis + '. ') if zone.basis else ''}Проверьте ограничения использования."),
                url=link, object=obj,
                priority=PropertyOpsQueue.Priority.HIGH if zone.kind != PropertyGeoZone.Kind.OTHER
                else PropertyOpsQueue.Priority.NORMAL,
                payload={"code": "zone", "zone": zone.pk, "value": hit["value"], "unit": hit["unit"]},
            )
            count += 1
    return count


# ---- зоны с особыми условиями -------------------------------------------------------------------

@transaction.atomic
def save_zone(subsystem, *, name: str, kind: str, raw, basis: str = "", user=None, zone=None) -> PropertyGeoZone:
    name = (name or "").strip()
    if not name:
        raise GeoError("Укажите наименование зоны")
    if kind not in PropertyGeoZone.Kind.values:
        kind = PropertyGeoZone.Kind.OTHER
    geometry = parse_geometry(raw)
    if is_line(geometry):
        raise GeoError("Зона задаётся полигоном")
    min_lat, min_lng, max_lat, max_lng = bbox(geometry)
    values = {
        "name": name[:255], "kind": kind, "basis": (basis or "").strip()[:255], "geometry": geometry,
        "area_m2": Decimal(str(round(area_m2(geometry), 1))),
        "min_lat": min_lat, "min_lng": min_lng, "max_lat": max_lat, "max_lng": max_lng,
        "author": user if getattr(user, "is_authenticated", False) else None,
    }
    if zone is None:
        return PropertyGeoZone.objects.create(subsystem=subsystem, **values)
    for key, value in values.items():
        setattr(zone, key, value)
    zone.save()
    return zone


def zones_feature_collection(subsystem, *, box=None) -> dict:
    qs = PropertyGeoZone.objects.filter(subsystem=subsystem, is_active=True)
    if box:
        qs = (qs.exclude(max_lat__lt=box[0]).exclude(min_lat__gt=box[2])
              .exclude(max_lng__lt=box[1]).exclude(min_lng__gt=box[3]))
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature", "geometry": zone.geometry,
        "properties": {"id": zone.pk, "title": zone.name, "kind": zone.get_kind_display(), "kind_code": zone.kind,
                       "basis": zone.basis, "area_geo": float(zone.area_m2)},
    } for zone in qs.order_by("-area_m2")]}


# ---- выдача для карты ---------------------------------------------------------------------------

def parse_bbox(raw: str):
    try:
        w, s, e, n = (float(v) for v in (raw or "").split(","))
    except ValueError:
        return None
    return (s, w, n, e) if s < n and w < e else None


def object_feature(obj: PropertyObject, *, today=None) -> dict | None:
    """Один объект для скачивания: контур, а если его нет — точка. Без геометрии — None."""
    from django.utils import timezone

    if obj.status != PropertyObject.Status.ACTIVE:
        return None
    contour = getattr(obj, "contour", None)
    point = getattr(obj, "point", None)
    if contour is not None:
        geometry, flags = contour.geometry, quick_flags(obj, contour)
        area_geo, length_geo = float(contour.area_m2), float(contour.length_m)
        source = contour.get_source_display()
    elif point is not None:
        geometry, flags = {"type": "Point", "coordinates": [float(point.lng), float(point.lat)]}, []
        area_geo = length_geo = source = None
    else:
        return None
    today = today or timezone.localdate()
    leased, msp, families = pmap._layer_sets(obj.subsystem, today)
    return {
        "type": "Feature", "geometry": geometry,
        "properties": {
            "id": obj.pk, "layer": pmap.layer_for(obj, leased, msp, families),
            "title": f"{obj.reg_number} — {obj.name}", "address": obj.address,
            "cadastral": obj.cadastral_number, "kind": obj.get_kind_display(),
            "area_geo": area_geo, "area_registry": float(obj.area) if obj.area else None,
            "length_geo": length_geo, "length_registry": float(obj.length_m) if obj.length_m else None,
            "line": is_line(geometry), "source": source, "flags": flags,
            "document": _has_document(obj),
            "url": reverse("property-object-detail", args=[obj.pk]),
        },
    }


def _has_document(obj: PropertyObject) -> bool:
    from delayu.models_property_docs import PropertyDocument

    return PropertyDocument.objects.filter(property_object=obj, file__isnull=False).exclude(
        status=PropertyDocument.Status.CANCELLED).exists()


def object_document(obj: PropertyObject):
    """Последний неаннулированный документ объекта, у которого есть файл."""
    from delayu.models_property_docs import PropertyDocument

    return (PropertyDocument.objects.filter(property_object=obj, file__isnull=False)
            .exclude(status=PropertyDocument.Status.CANCELLED).select_related("file")
            .order_by("-created_at", "-pk").first())


def feature_collection(subsystem, *, box=None, layers=None, today=None) -> dict:
    """GeoJSON контуров активных объектов; box = (min_lat, min_lng, max_lat, max_lng)."""
    from django.utils import timezone

    today = today or timezone.localdate()
    leased, msp, families = pmap._layer_sets(subsystem, today)
    wanted = set(layers) & pmap.LAYER_CODES if layers else pmap.LAYER_CODES
    qs = (PropertyObjectContour.objects.filter(object__subsystem=subsystem, object__status=PropertyObject.Status.ACTIVE)
          .select_related("object", "object__point"))
    if box:
        qs = (qs.exclude(max_lat__lt=box[0]).exclude(min_lat__gt=box[2])
              .exclude(max_lng__lt=box[1]).exclude(min_lng__gt=box[3]))
    features = []
    from delayu.models_property_docs import PropertyDocument

    with_file = set(PropertyDocument.objects.filter(
        subsystem=subsystem, file__isnull=False).exclude(status=PropertyDocument.Status.CANCELLED)
        .values_list("property_object_id", flat=True))
    for contour in qs.order_by("-area_m2"):
        obj = contour.object
        layer = pmap.layer_for(obj, leased, msp, families)
        if layer not in wanted:
            continue
        features.append({
            "type": "Feature", "geometry": contour.geometry,
            "properties": {
                "id": obj.pk, "layer": layer, "title": f"{obj.reg_number} — {obj.name}", "address": obj.address,
                "cadastral": obj.cadastral_number, "kind": obj.get_kind_display(),
                "area_geo": float(contour.area_m2), "area_registry": float(obj.area) if obj.area else None,
                "length_geo": float(contour.length_m), "length_registry": float(obj.length_m) if obj.length_m else None,
                "line": is_line(contour.geometry),
                "source": contour.get_source_display(), "flags": quick_flags(obj, contour),
                "document": obj.pk in with_file,
                "url": reverse("property-object-detail", args=[obj.pk]),
            },
        })
    return {"type": "FeatureCollection", "features": features}


def without_contour_count(subsystem) -> int:
    """Объекты недвижимости, для которых контур ещё не задан."""
    return (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
                                          subsection__startswith="1.", kind__in=GEO_KINDS, contour__isnull=True).count())
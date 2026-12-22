"""Карта объектов контура: слои по правовому режиму, точки из геокодера и обследований."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyObject, PropertyObjectPoint

LAYERS = (
    ("lease", "В аренде и пользовании", "#1f3a68"),
    ("treasury", "Казна, свободные", "#2e7d32"),
    ("msp", "Перечень МСП", "#0277bd"),
    ("families", "Фонд для многодетных", "#8e24aa"),
    ("special", "Бесхозяйное и выморочное", "#c62828"),
    ("other", "Хозведение, оперуправление, прочие", "#757575"),
)
LAYER_CODES = {code for code, *_ in LAYERS}
# Краснодар с пригородами: точки вне рамки — ошибка геокодера.
BOUNDS = ((Decimal("44.85"), Decimal("38.70")), (Decimal("45.30"), Decimal("39.35")))


def in_bounds(lat: Decimal, lng: Decimal) -> bool:
    (lat0, lng0), (lat1, lng1) = BOUNDS
    return lat0 <= lat <= lat1 and lng0 <= lng <= lng1


def parse_point(lat, lng) -> tuple[Decimal, Decimal] | None:
    try:
        point = Decimal(str(lat)).quantize(Decimal("0.000001")), Decimal(str(lng)).quantize(Decimal("0.000001"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return point if in_bounds(*point) else None


def save_point(obj: PropertyObject, lat, lng, *, source: str, user=None, precision: str = "") -> PropertyObjectPoint | None:
    """Точку из обследования или ручную геокодер не перезаписывает."""
    point = parse_point(lat, lng)
    if point is None:
        return None
    existing = PropertyObjectPoint.objects.filter(object=obj).first()
    if existing and source == PropertyObjectPoint.Source.GEOCODER and existing.source != PropertyObjectPoint.Source.GEOCODER:
        return existing
    author = user if getattr(user, "is_authenticated", False) else None
    obj_point, _ = PropertyObjectPoint.objects.update_or_create(
        object=obj, defaults={"lat": point[0], "lng": point[1], "source": source, "precision": precision[:16],
                              "author": author})
    return obj_point


def _layer_sets(subsystem, today: date):
    from delayu.models_property import PropertyLegalState
    from delayu.models_property_contracts import LeaseContract

    leased = set(LeaseContract.objects.filter(subsystem=subsystem, status=LeaseContract.Status.ACTIVE)
                 .values_list("items__object", flat=True))
    states = (PropertyLegalState.objects.filter(object__subsystem=subsystem, date_from__lte=today)
              .filter(Q(date_to__isnull=True) | Q(date_to__gte=today)).values_list("object_id", "kind"))
    msp = {pk for pk, kind in states if kind == "smp_list"}
    families = {pk for pk, kind in states if kind == "large_families"}
    return leased, msp, families


def layer_for(obj: PropertyObject, leased: set, msp: set, families: set) -> str:
    if obj.pk in families:
        return "families"
    if obj.pk in msp:
        return "msp"
    if obj.pk in leased:
        return "lease"
    return "treasury" if obj.in_treasury else "other"


def points(subsystem, *, layers=None, today: date | None = None) -> dict:
    """Объекты для карты. Без координат — с адресом для геокодирования в браузере."""
    today = today or timezone.localdate()
    leased, msp, families = _layer_sets(subsystem, today)
    wanted = set(layers) & LAYER_CODES if layers else LAYER_CODES
    result, counts = [], {code: 0 for code in LAYER_CODES}
    from delayu.models_property_docs import PropertyDocument

    has_file = PropertyDocument.objects.filter(property_object=OuterRef("pk"), file__isnull=False).exclude(
        status=PropertyDocument.Status.CANCELLED)
    objects = (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
               .filter(subsection__startswith="1.").select_related("point", "holder", "contour")
               .annotate(has_document=Exists(has_file)))
    for obj in objects:
        layer = layer_for(obj, leased, msp, families)
        counts[layer] += 1
        if layer not in wanted:
            continue
        point = getattr(obj, "point", None)
        result.append({
            "id": obj.pk, "layer": layer, "title": f"{obj.reg_number} — {obj.name}", "address": obj.address,
            "cadastral": obj.cadastral_number, "lat": float(point.lat) if point else None,
            "lng": float(point.lng) if point else None, "source": point.source if point else "",
            "contour": getattr(obj, "contour", None) is not None,
            "document": bool(obj.has_document),
            "url": reverse("property-object-detail", args=[obj.pk]),
        })
    from delayu.models_property_special import SpecialCase

    for case in SpecialCase.objects.filter(subsystem=subsystem, kind__in=("ownerless", "escheat"),
                                           status__in=("identified", "accounted", "court", "inheritance", "right")):
        counts["special"] += 1
        if "special" in wanted:
            result.append({
                "id": f"s{case.pk}", "layer": "special", "title": f"{case.number} — {case.name}", "address": case.address,
                "cadastral": case.cadastral_number, "lat": None, "lng": None, "source": "",
                "url": reverse("property-special-detail", args=[case.pk]), "readonly": True, "document": False,
            })
    return {"points": result, "counts": counts}

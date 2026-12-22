"""Карта объектов реестра со слоями по правовому режиму."""

import json
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import TemplateView

from delayu.models_property import (
    PropertyGeoZone,
    PropertyObject,
    PropertyObjectContour,
    PropertyObjectPoint,
)
from delayu.property.casework import CaseworkView
from delayu.services import property_geo as geo
from delayu.services import property_map as svc
from delayu.services import property_nspd as nspd

MAX_UPLOAD = 5 * 1024 * 1024


class ObjectsMapView(CaseworkView, TemplateView):
    module_code = "P01"
    template_name = "property/objects_map.html"
    page_title = "Карта объектов"

    def get(self, request, *args, **kwargs):
        if request.GET.get("format") == "json":
            return JsonResponse(svc.points(self.get_subsystem(), layers=request.GET.getlist("layer")))
        if request.GET.get("format") == "zones":
            return JsonResponse(geo.zones_feature_collection(self.get_subsystem(), box=geo.parse_bbox(request.GET.get("bbox"))),
                                json_dumps_params={"ensure_ascii": False})
        if request.GET.get("format") == "geojson" and request.GET.get("object"):
            return self._object_geojson(request.GET.get("object"), download=request.GET.get("download") == "1")
        if request.GET.get("format") == "geojson":
            data = geo.feature_collection(self.get_subsystem(), box=geo.parse_bbox(request.GET.get("bbox")),
                                          layers=request.GET.getlist("layer"))
            return JsonResponse(data, json_dumps_params={"ensure_ascii": False})
        if request.GET.get("format") == "document":
            return self._object_document(request.GET.get("object"))
        return super().get(request, *args, **kwargs)

    def _own_object(self, pk):
        if not str(pk).isdigit():
            raise Http404
        return get_object_or_404(PropertyObject, subsystem=self.get_subsystem(), pk=int(pk))

    def _object_geojson(self, pk, *, download: bool):
        obj = self._own_object(pk)
        feature = geo.object_feature(obj)
        if feature is None:
            raise Http404
        body = json.dumps({"type": "FeatureCollection", "features": [feature]}, ensure_ascii=False)
        response = HttpResponse(body, content_type="application/geo+json; charset=utf-8")
        if download:
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in obj.reg_number) or "object"
            response["Content-Disposition"] = f'attachment; filename="{safe}.geojson"'
        return response

    def _object_document(self, pk):
        obj = self._own_object(pk)
        doc = geo.object_document(obj)
        if doc is None or not doc.file_id:
            raise Http404
        stored = doc.file.file
        name = Path(stored.name).name
        return FileResponse(stored.open("rb"), as_attachment=True, filename=name)

    def post(self, request, *args, **kwargs):
        """Сохранение точки: результат геокодера из браузера или ручная правка перетаскиванием метки."""
        self.require("change")
        try:
            data = json.loads(request.body or b"{}")
        except ValueError:
            return JsonResponse({"error": "Некорректный запрос"}, status=400)
        obj = get_object_or_404(PropertyObject, subsystem=self.get_subsystem(), pk=data.get("id"))
        source = data.get("source") if data.get("source") in (PropertyObjectPoint.Source.GEOCODER,
                                                              PropertyObjectPoint.Source.MANUAL) else "geocoder"
        point = svc.save_point(obj, data.get("lat"), data.get("lng"), source=source, user=request.user,
                               precision=str(data.get("precision") or ""))
        if point is None:
            return JsonResponse({"error": "Точка вне границ муниципального образования"}, status=400)
        return JsonResponse({"id": obj.pk, "lat": float(point.lat), "lng": float(point.lng), "source": point.source})

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        data = svc.points(self.get_subsystem())
        ctx.update(
            layers=[{"code": code, "label": label, "color": color, "count": data["counts"][code]}
                    for code, label, color in svc.LAYERS],
            map_data=data["points"],
            without_point=sum(1 for p in data["points"] if p["lat"] is None),
            contour_count=sum(1 for p in data["points"] if p.get("contour")),
            without_contour=geo.without_contour_count(self.get_subsystem()),
            can_change=self.can("change"),
            yandex_key=getattr(settings, "YANDEX_MAPS_API_KEY", ""),
        )
        return ctx


class ObjectContourView(CaseworkView, TemplateView):
    """Контур объекта: просмотр на карте, рисование, загрузка GeoJSON, сведения НСПД, проверки."""

    module_code = "P01"
    template_name = "property/object_contour.html"

    def get_obj(self):
        if not hasattr(self, "obj"):
            self.obj = self.get_object_or_404(self.kwargs["pk"])
        return self.obj

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        obj = self.get_obj()
        checks = geo.check_object(obj)
        check = self.nspd_check(obj)
        point = getattr(obj, "point", None)
        ctx.update(
            obj=obj, page_title=f"Контур: {obj.reg_number}", contour=checks["contour"], findings=checks["findings"],
            overlaps=checks["overlaps"], point=point,
            geometry=checks["contour"].geometry if checks["contour"] else None,
            is_line=bool(checks["contour"]) and geo.is_line(checks["contour"].geometry),
            zone_hits=checks["zones"], zones_data=geo.zones_feature_collection(self.get_subsystem()),
            point_data={"lat": float(point.lat), "lng": float(point.lng)} if point else None,
            can_change=self.can("change") and obj.status == PropertyObject.Status.ACTIVE
            and obj.kind in geo.GEO_KINDS and obj.subsection.startswith("1."),
            nspd_enabled=nspd.enabled() and bool(obj.cadastral_number),
            nspd_check=check, nspd_geometry=(check or {}).get("geometry"),
            yandex_key=getattr(settings, "YANDEX_MAPS_API_KEY", ""),
        )
        return ctx

    def post(self, request, *args, **kwargs):
        self.require("change")
        obj = self.get_obj()
        action = request.POST.get("action", "save")
        try:
            if action == "delete":
                if geo.delete_contour(obj):
                    messages.success(request, "Контур удалён. Точка объекта сохранена.")
            elif action == "nspd":
                geo.save_contour(obj, nspd.fetch_contour(obj.cadastral_number),
                                 source=PropertyObjectContour.Source.NSPD, user=request.user)
                self._close_nspd_task(obj, request.user, "Приняты границы НСПД")
                messages.success(request, "Контур загружен из НСПД.")
            elif action == "nspd_compare":
                result = nspd.compare_with_nspd(obj, user=request.user)
                text = (f"Совпадение с НСПД {result['iou'] * 100:.0f} %, сдвиг центров около {result['shift_m']:g} м, "
                        f"площадь по НСПД {result['area_theirs']:g} кв. м.")
                (messages.success if result["match"] else messages.warning)(
                    request, ("Границы совпадают с НСПД. " if result["match"] else "Границы расходятся с НСПД. ") + text)
            else:
                upload = request.FILES.get("file")
                if upload is not None:
                    if upload.size > MAX_UPLOAD:
                        raise geo.GeoError("Файл больше 5 МБ")
                    try:
                        raw, source = upload.read().decode("utf-8-sig"), PropertyObjectContour.Source.FILE
                    except UnicodeDecodeError as exc:
                        raise geo.GeoError("Файл должен быть в кодировке UTF-8") from exc
                else:
                    raw, source = request.POST.get("geometry", ""), PropertyObjectContour.Source.DRAWN
                if not raw.strip():
                    raise geo.GeoError("Нарисуйте контур на карте или выберите файл GeoJSON")
                geo.save_contour(obj, raw, source=source, user=request.user)
                messages.success(request, "Контур сохранён.")
        except geo.GeoError as exc:
            messages.error(request, str(exc))
        return redirect("property-object-contour", pk=obj.pk)

    @staticmethod
    def _close_nspd_task(obj, user, text):
        from delayu.models_property_ops import PropertyOpsQueue
        from delayu.services import property_ops as ops

        for item in PropertyOpsQueue.objects.filter(
                subsystem=obj.subsystem, fingerprint=nspd.nspd_fingerprint(obj),
                status__in=(PropertyOpsQueue.Status.OPEN, PropertyOpsQueue.Status.IN_PROGRESS)):
            ops.resolve(item, user=user, resolution=text)

    def nspd_check(self, obj):
        from delayu.models_property_ops import PropertyOpsQueue

        item = (PropertyOpsQueue.objects.filter(subsystem=obj.subsystem, fingerprint=nspd.nspd_fingerprint(obj),
                                                status__in=(PropertyOpsQueue.Status.OPEN, PropertyOpsQueue.Status.IN_PROGRESS))
                .first())
        return item.payload if item and item.payload.get("code") == "nspd" else None


class GeoZonesView(CaseworkView, TemplateView):
    """Справочник зон с особыми условиями: загрузка полигонов, включение и отключение, удаление."""

    module_code = "P01"
    template_name = "property/geo_zones.html"
    page_title = "Зоны с особыми условиями"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            zones=PropertyGeoZone.objects.filter(subsystem=self.get_subsystem()),
            kinds=PropertyGeoZone.Kind.choices, can_change=self.can("change"),
        )
        return ctx

    def post(self, request, *args, **kwargs):
        self.require("change")
        subsystem = self.get_subsystem()
        action = request.POST.get("action", "add")
        try:
            if action == "add":
                upload = request.FILES.get("file")
                if upload is not None:
                    if upload.size > MAX_UPLOAD:
                        raise geo.GeoError("Файл больше 5 МБ")
                    try:
                        raw = upload.read().decode("utf-8-sig")
                    except UnicodeDecodeError as exc:
                        raise geo.GeoError("Файл должен быть в кодировке UTF-8") from exc
                else:
                    raw = request.POST.get("geometry", "")
                if not raw.strip():
                    raise geo.GeoError("Выберите файл GeoJSON или вставьте геометрию")
                geo.save_zone(subsystem, name=request.POST.get("name", ""), kind=request.POST.get("kind", ""), raw=raw,
                              basis=request.POST.get("basis", ""), user=request.user)
                messages.success(request, "Зона добавлена. Очередь работ обновлена по пересечениям.")
            else:
                zone = get_object_or_404(PropertyGeoZone, subsystem=subsystem, pk=request.POST.get("zone"))
                if action == "delete":
                    zone.delete()
                    messages.success(request, "Зона удалена.")
                elif action == "toggle":
                    zone.is_active = not zone.is_active
                    zone.save(update_fields=["is_active", "updated_at"])
                    messages.success(request, "Зона " + ("включена." if zone.is_active else "отключена."))
            geo.scan_geo(subsystem)
        except geo.GeoError as exc:
            messages.error(request, str(exc))
        return redirect("property-geo-zones")

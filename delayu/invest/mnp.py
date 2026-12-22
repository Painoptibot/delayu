"""Экраны инвестконтура: карта МНП."""

from django.http import HttpResponse, JsonResponse
from django.views import View
from delayu.mixins import ModulePermissionMixin
from delayu.services.invest_mnp import InvestMnpError, fetch_mnp_wfs
from delayu.services.invest_mnp_store import (
    query_features_geojson,
    read_tile_bytes,
    render_viewport_png,
)
from delayu.invest.base import (
    InvestSubsystemMixin,
)

class InvestMnpTileView(InvestSubsystemMixin, ModulePermissionMixin, View):
    """Serve local MNP PNG tile (no upstream)."""

    def get(self, request, z: int, x: int, y: int, *args, **kwargs):
        try:
            z_i, x_i, y_i = int(z), int(x), int(y)
        except (TypeError, ValueError):
            return HttpResponse(status=400)
        if z_i < 0 or z_i > 18 or x_i < 0 or y_i < 0:
            return HttpResponse(status=400)
        content = read_tile_bytes(z_i, x_i, y_i)
        response = HttpResponse(content, content_type="image/png")
        # Avoid sticky browser cache of empty/transparent placeholders.
        response["Cache-Control"] = "public, max-age=120, must-revalidate"
        return response

class InvestMnpViewportView(InvestSubsystemMixin, ModulePermissionMixin, View):
    """Compose local tiles / GeoJSON / live WMS for map viewport."""

    def get(self, request, *args, **kwargs):
        try:
            content = render_viewport_png(
                bbox=request.GET.get("bbox") or "",
                width=int(request.GET.get("width") or 256),
                height=int(request.GET.get("height") or 256),
                mode=request.GET.get("mode"),
                zoom=request.GET.get("zoom"),
                allow_live=(
                    None
                    if request.GET.get("live") in (None, "")
                    else str(request.GET.get("live")).lower() in ("1", "true", "yes", "on")
                ),
            )
        except (InvestMnpError, ValueError, TypeError) as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        response = HttpResponse(content, content_type="image/png")
        response["Cache-Control"] = "public, max-age=300, must-revalidate"
        return response

class InvestMnpFeaturesView(InvestSubsystemMixin, ModulePermissionMixin, View):
    """GeoJSON features from local MNP store."""

    def get(self, request, *args, **kwargs):
        try:
            data = query_features_geojson(
                bbox=request.GET.get("bbox") or "",
                max_features=request.GET.get("max_features"),
            )
        except InvestMnpError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse(data, json_dumps_params={"ensure_ascii": False})

class InvestMnpWmsProxyView(InvestSubsystemMixin, ModulePermissionMixin, View):
    """Compat: bbox image from local tile mosaic / vector / live."""

    def get(self, request, *args, **kwargs):
        try:
            content = render_viewport_png(
                bbox=request.GET.get("bbox") or "",
                width=int(request.GET.get("width") or 256),
                height=int(request.GET.get("height") or 256),
                mode=request.GET.get("mode"),
                zoom=request.GET.get("zoom"),
            )
        except (InvestMnpError, ValueError, TypeError) as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        response = HttpResponse(content, content_type="image/png")
        response["Cache-Control"] = "public, max-age=60, must-revalidate"
        return response

class InvestMnpWfsProxyView(InvestSubsystemMixin, ModulePermissionMixin, View):
    """Compat: alias to local features store."""

    def get(self, request, *args, **kwargs):
        try:
            data = fetch_mnp_wfs(
                bbox=request.GET.get("bbox") or "",
                subsystem=self.get_subsystem(),
                max_features=request.GET.get("max_features"),
            )
        except InvestMnpError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse(data, json_dumps_params={"ensure_ascii": False})

__all__ = [
    'InvestMnpTileView',
    'InvestMnpViewportView',
    'InvestMnpFeaturesView',
    'InvestMnpWmsProxyView',
    'InvestMnpWfsProxyView',
]

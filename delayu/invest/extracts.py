"""Экраны инвестконтура: выписки."""

import json
from django.conf import settings
from django.contrib import messages
from django.core.serializers.json import DjangoJSONEncoder
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, ListView
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestExtract
from delayu.services.access import user_can
from delayu.services.invest_extract_mnp import (
    intersections_from_extract,
    refresh_extract_mnp_intersections,
)
from delayu.services.invest_extracts import (
    InvestExtractError,
    attach_extract_to_package,
    ensure_extract_for_site,
    extract_geometry_for_map,
    generate_mock_contour,
    import_extract_geometry,
    mark_extract_received,
    verify_extract,
)
from delayu.services.invest_mnp import mnp_map_config
from delayu.services.invest_mnp_store import store_status
from delayu.services.invest_mnp_styles import map_style_config
from delayu.services.invest_scope import sites_for_membership
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
    _forbidden_with_message,
)

class InvestExtractListView(InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestExtract
    template_name = "invest/extracts_list.html"
    context_object_name = "extracts"
    page_title = "Выкопировки"
    paginate_by = 50

    def get_queryset(self):
        membership = self.get_membership()
        qs = (
            InvestExtract.objects.filter(subsystem=membership.subsystem, site__in=sites_for_membership(membership))
            .select_related("site", "site__organization", "project", "requested_by")
            .order_by("-updated_at")
        )
        status = (self.request.GET.get("status") or "").strip()
        if status:
            qs = qs.filter(status=status)
        org = (self.request.GET.get("org") or "").strip()
        if org.isdigit():
            qs = qs.filter(site__organization_id=int(org))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        ctx["status_choices"] = InvestExtract.Status.choices
        ctx["filter_status"] = self.request.GET.get("status") or ""
        ctx["filter_org"] = self.request.GET.get("org") or ""
        from delayu.models import Organization

        ctx["orgs"] = Organization.objects.filter(subsystem=membership.subsystem).order_by("name")
        ctx["can_change"] = user_can(self.request.user, self.module_code, "change")
        return ctx

class InvestExtractDetailView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestExtract
    template_name = "invest/extract_detail.html"
    context_object_name = "extract"
    page_title = "Выкопировка"
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        membership = self.get_membership()
        return InvestExtract.objects.filter(
            subsystem=membership.subsystem,
            site__in=sites_for_membership(membership),
        ).select_related("site", "site__organization", "project")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = user_can(self.request.user, self.module_code, "change")
        geom = extract_geometry_for_map(self.object if self.object.geometry else None)
        ctx["extract_map"] = geom
        ctx["extract_map_json"] = json.dumps(geom, cls=DjangoJSONEncoder, ensure_ascii=False) if geom else "null"
        ctx["type_choices"] = InvestExtract.ExtractType.choices
        mnp_snap = intersections_from_extract(self.object)
        ctx["mnp_intersections"] = mnp_snap
        ctx["mnp_intersections_json"] = json.dumps(mnp_snap, cls=DjangoJSONEncoder, ensure_ascii=False)
        mnp_cfg = mnp_map_config(self.get_membership().subsystem)
        mnp_store = store_status()
        ctx["mnp_config"] = mnp_cfg
        ctx["mnp_store"] = mnp_store
        ctx["mnp_config_json"] = json.dumps(
            {
                "tileUrlTemplate": reverse(
                    "invest-mnp-tile", kwargs={"z": 99, "x": 88, "y": 77}
                ).replace("/99/88/77.png", "/{z}/{x}/{y}.png"),
                "viewportProxy": reverse("invest-mnp-viewport"),
                "tileZmax": int(getattr(settings, "INVEST_MNP_TILE_ZMAX", 12)),
                "vectorZoom": int(getattr(settings, "INVEST_MNP_VECTOR_ZOOM", 11)),
                "detailZoom": int(getattr(settings, "INVEST_MNP_DETAIL_ZOOM", 12)),
                "viewportMode": str(getattr(settings, "INVEST_MNP_VIEWPORT_MODE", "auto") or "auto"),
                "liveWms": bool(getattr(settings, "INVEST_MNP_LIVE_WMS", True)),
                "styles": map_style_config(),
                "featuresProxy": reverse("invest-mnp-features"),
                "wmsProxy": reverse("invest-mnp-wms"),
                "wfsProxy": reverse("invest-mnp-wfs"),
                "viewerUrl": mnp_cfg["viewer_url"],
                "enabled": mnp_cfg["enabled"],
                "maxFeatures": mnp_cfg["max_features"],
                "store": mnp_store,
            },
            ensure_ascii=False,
        )
        return ctx

    def post(self, request, *args, **kwargs):
        if not user_can(request.user, self.module_code, "change"):
            return _forbidden_with_message(request, "Недостаточно прав")
        self.object = self.get_object()
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "request":
                ensure_extract_for_site(
                    self.object.site,
                    reason="manual",
                    user=request.user,
                    project=self.object.project,
                    force=True,
                )
                messages.success(request, "Запрос выкопировки создан/обновлён.")
            elif action == "upload":
                uploaded = request.FILES.get("file")
                if not uploaded:
                    messages.error(request, "Выберите файл.")
                else:
                    mark_extract_received(self.object, user=request.user, uploaded_file=uploaded)
                    messages.success(request, "Файл загружен, статус: получена.")
            elif action == "mock":
                generate_mock_contour(self.object, user=request.user)
                messages.success(request, "Mock-контур сгенерирован.")
            elif action == "import_geometry":
                uploaded = request.FILES.get("geometry_file")
                raw = request.POST.get("geometry_json") or ""
                if uploaded:
                    import_extract_geometry(
                        self.object,
                        raw=uploaded.read(),
                        filename=uploaded.name,
                        user=request.user,
                    )
                elif raw.strip():
                    import_extract_geometry(self.object, raw=raw, filename="inline.geojson", user=request.user)
                else:
                    raise InvestExtractError("Укажите GeoJSON или файл")
                messages.success(request, "Геометрия импортирована.")
            elif action == "verify":
                verify_extract(self.object, user=request.user, attach=True)
                messages.success(request, "Выкопировка проверена и приложена к пакету.")
            elif action == "attach":
                attach_extract_to_package(self.object, user=request.user)
                messages.success(request, "Выкопировка приложена к пакету.")
            elif action == "recalc_mnp":
                snap = refresh_extract_mnp_intersections(self.object)
                messages.success(
                    request,
                    f"Пересечения с генпланом пересчитаны: зон {snap.get('count', 0)}"
                    f", жёстких {snap.get('hard_count', 0)}.",
                )
            else:
                messages.warning(request, "Неизвестное действие.")
        except InvestExtractError as exc:
            messages.error(request, str(exc))
        return redirect(reverse("invest-extract-detail", args=[self.object.pk]))

class InvestSiteExtractRequestView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        site = get_object_or_404(sites_for_membership(self.get_membership()), pk=kwargs["pk"])
        extract = ensure_extract_for_site(site, reason="manual_site", user=request.user, force=True)
        messages.success(request, "Запрос выкопировки создан.")
        if extract:
            return redirect(reverse("invest-extract-detail", args=[extract.pk]))
        return redirect(reverse("invest-site-detail", args=[site.pk]))

__all__ = [
    'InvestExtractListView',
    'InvestExtractDetailView',
    'InvestSiteExtractRequestView',
]

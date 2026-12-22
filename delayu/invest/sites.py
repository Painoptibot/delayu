"""Экраны инвестконтура: площадки и брони."""

import json
from django.conf import settings
from django.contrib import messages
from django.core.serializers.json import DjangoJSONEncoder
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, TemplateView, UpdateView
from delayu.forms_invest import InvestSiteForm
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestProjectSite, InvestSite, InvestSmevRequest
from delayu.services.access import user_can
from delayu.services.invest_booking import (
    InvestBookingError,
    book_site,
    expire_overdue_bookings,
    select_site,
)
from delayu.services.invest_extracts import (
    ensure_extract_for_site,
    extract_geometry_for_map,
    latest_map_extract,
)
from delayu.services.invest_fgistp import (
    ensure_fgistp_for_site,
    fgistp_geometry_for_map,
    latest_map_fgistp,
)
from delayu.services.invest_mnp import mnp_map_config
from delayu.services.invest_mnp_store import store_status
from delayu.services.invest_mnp_styles import map_style_config
from delayu.services.invest_flags import ensure_automation_config, flag_enabled
from delayu.services.invest_scope import projects_for_membership, sites_for_membership
from delayu.services.invest_pipeline import auto_smev_enrich_site
from delayu.services.yandex_maps import YandexGeocodeError, geocode_address
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
    _with_odysseus_cta,
    _can_admin_override,
    _with_opendata_context,
    _coordinates_for_site,
    _restriction_zones_for_map,
    _booking_info_for_site,
    _smev_payload_summary,
    _smev_field_diff,
    _campaign_progress,
)

class InvestSiteListView(InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestSite
    template_name = "invest/sites_list.html"
    context_object_name = "sites"
    page_title = "Инвестплощадки"
    paginate_by = 25

    def get_queryset(self):
        return sites_for_membership(self.get_membership()).select_related("organization")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_create_site"] = user_can(self.request.user, self.module_code, "create")
        ctx["can_change_site"] = user_can(self.request.user, self.module_code, "change")
        return ctx

class InvestSiteCampaignView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/sites_campaign.html"
    page_title = "Кампании актуализации МО"
    required_action = "change"
    http_method_names = ["get", "post", "head", "options"]

    def _organizations(self):
        membership = self.get_membership()
        qs = membership.subsystem.organizations.filter(is_active=True).order_by("name")
        if membership.role.code == "invest_mo":
            qs = qs.filter(pk=membership.organization_id)
        return qs

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        organization = get_object_or_404(self._organizations(), pk=request.POST.get("organization"))
        campaign_id = f"mo-refresh-{organization.pk}-{timezone.now().strftime('%Y%m%d%H%M%S')}"
        requested_at = timezone.now().isoformat()
        sites = list(sites_for_membership(membership).filter(organization=organization))
        for site in sites:
            external_ids = dict(site.external_ids or {})
            external_ids["mo_refresh"] = {
                "campaign_id": campaign_id,
                "status": "queued",
                "requested_at": requested_at,
                "organization_id": organization.pk,
            }
            site.external_ids = external_ids
            site.save(update_fields=["external_ids", "updated_at"])
        messages.success(request, f"Кампания актуализации создана: {len(sites)} площадок.")
        return redirect(reverse("invest-sites-campaign"))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sites = list(sites_for_membership(self.get_membership()).select_related("organization"))
        ctx["organizations"] = self._organizations()
        ctx["campaigns"] = _campaign_progress(sites)
        return ctx

class InvestSiteMapView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/sites_map.html"
    page_title = "Карта инвестплощадок"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sites = (
            sites_for_membership(self.get_membership())
            .select_related("organization")
            .prefetch_related("project_links__project")
        )
        org_filter = (self.request.GET.get("org") or "").strip()
        if org_filter:
            if org_filter.isdigit():
                sites = sites.filter(organization_id=int(org_filter))
            else:
                sites = sites.filter(organization__code=org_filter)
        booking_filter = (self.request.GET.get("booking") or "").strip()
        if booking_filter:
            sites = sites.filter(project_links__role=booking_filter).distinct()
        mapped_sites = []
        map_points = []
        for site in sites:
            lat, lon = _coordinates_for_site(site)
            booking_info = _booking_info_for_site(site)
            booking_badge = booking_info.get("badge") or ""
            zones = _restriction_zones_for_map(site)
            has_coordinates = bool(lat and lon)
            mapped_sites.append({
                "site": site,
                "latitude": lat,
                "longitude": lon,
                "has_coordinates": has_coordinates,
                "booking_badge": booking_badge,
                "restriction_zones": zones,
            })
            if has_coordinates:
                map_extract = latest_map_extract(site)
                map_fgistp = latest_map_fgistp(site)
                map_points.append({
                    "lat": float(lat),
                    "lon": float(lon),
                    "name": site.name,
                    "cadastral": site.cadastral_number,
                    "url": reverse("invest-site-detail", args=[site.pk]),
                    "orgName": site.organization.name if site.organization_id else "",
                    "statusLabel": site.get_status_display(),
                    "areaHa": str(site.area_ha) if site.area_ha is not None else "",
                    "bookingBadge": booking_badge,
                    "projectName": booking_info.get("projectName") or "",
                    "projectCode": booking_info.get("projectCode") or "",
                    "projectUrl": booking_info.get("projectUrl") or "",
                    "restrictionZones": zones,
                    "zoneCount": len(zones),
                    "hasExtract": bool(map_extract and getattr(map_extract, "geometry", None)),
                    "hasFgistp": bool(map_fgistp and getattr(map_fgistp, "geometry", None)),
                    "smevRgisIntersections": (site.external_ids or {}).get("smev_rgis_intersections") or "",
                    "extractGeometry": extract_geometry_for_map(map_extract),
                    "fgistpGeometry": fgistp_geometry_for_map(map_fgistp),
                })
        ctx["mapped_sites"] = mapped_sites
        ctx["map_points_json"] = json.dumps(map_points, cls=DjangoJSONEncoder, ensure_ascii=False)
        ctx["has_coordinates"] = any(entry["has_coordinates"] for entry in mapped_sites)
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

class InvestSiteCompareView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/sites_compare.html"
    page_title = "Сравнение площадок"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        raw_ids = (self.request.GET.get("ids") or "").replace(";", ",").split(",")
        ids = []
        for raw_id in raw_ids:
            if raw_id.strip().isdigit():
                ids.append(int(raw_id.strip()))
            if len(ids) == 3:
                break
        sites = list(
            sites_for_membership(self.get_membership())
            .filter(pk__in=ids)
            .select_related("organization")
        )
        site_by_id = {site.pk: site for site in sites}
        ctx["sites"] = [site_by_id[site_id] for site_id in ids if site_id in site_by_id]
        ctx["requested_ids"] = ",".join(str(site_id) for site_id in ids)
        return ctx

class InvestBookingsView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestProjectSite
    template_name = "invest/bookings.html"
    context_object_name = "bookings"
    page_title = "Брони площадок"
    required_action = "change"
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        membership = self.get_membership()
        return (
            InvestProjectSite.objects.filter(
                project__in=projects_for_membership(membership),
                site__in=sites_for_membership(membership),
                role__in=(InvestProjectSite.Role.BOOKED, InvestProjectSite.Role.SELECTED),
            )
            .select_related("project", "project__organization", "site", "site__organization")
            .order_by("booked_until", "project__code", "site__cadastral_number")
        )

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "expire":
            expired = expire_overdue_bookings(subsystem=self.get_subsystem())
            messages.success(request, f"Просроченные брони сняты: {expired}.")
        return redirect(reverse("invest-bookings"))

class InvestSiteDetailView(InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestSite
    template_name = "invest/site_detail.html"
    context_object_name = "site"
    page_title = "Инвестплощадка"

    def get_queryset(self):
        return sites_for_membership(self.get_membership()).select_related("organization")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        ctx["can_change_site"] = user_can(self.request.user, self.module_code, "change")
        ctx["can_booking_override"] = _can_admin_override(self.request.user, membership)
        ctx["project_links"] = self.object.project_links.select_related("project", "project__organization")
        ctx["projects"] = projects_for_membership(membership).select_related("organization").order_by("code")
        ctx["smev_requests"] = self.object.smev_requests.all()[:10]
        flags = ensure_automation_config(self.object.subsystem).get_flags()
        ctx["smev_live_pending_mode"] = bool(flags.get("smev_live") and not flags.get("smev_mock"))
        egrn_requests = self.object.smev_requests.filter(service=InvestSmevRequest.Service.EGRN)[:10]
        ctx["egrn_history"] = [
            {
                "request": request,
                "payload_summary": _smev_payload_summary(request.response_payload),
                "field_diff": _smev_field_diff(request.response_payload),
            }
            for request in egrn_requests
        ]
        ctx["smev_services"] = InvestSmevRequest.Service.choices
        ctx["smev_apply_fields"] = [
            "address",
            "land_category",
            "vri",
            "right_type",
            "encumbrances",
            "zone_info",
            "area_ha",
            "latitude",
            "longitude",
        ]
        ctx["smev_rgis_intersections"] = (self.object.external_ids or {}).get("smev_rgis_intersections")
        ctx["extracts"] = self.object.extracts.select_related("project", "requested_by", "verified_by").all()[:20]
        ctx["extract_map"] = extract_geometry_for_map(latest_map_extract(self.object))
        ctx["fgistp_records"] = self.object.fgistp_records.select_related("project", "requested_by", "verified_by").all()[:20]
        ctx["fgistp_map"] = fgistp_geometry_for_map(latest_map_fgistp(self.object))
        _with_opendata_context(
            ctx,
            entity=self.object,
            verify_url=reverse("invest-verification-site", args=[self.object.pk]),
            can_verify=ctx["can_change_site"],
        )
        return _with_odysseus_cta(self.request, ctx, membership=membership, site=self.object)

class InvestSiteCreateView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, CreateView):
    model = InvestSite
    form_class = InvestSiteForm
    template_name = "invest/site_form.html"
    page_title = "Новая инвестплощадка"
    required_action = "create"
    success_url = reverse_lazy("invest-sites")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["membership"] = self.get_membership()
        return kwargs

    def form_valid(self, form):
        form.instance.subsystem = self.get_subsystem()
        membership = self.get_membership()
        if membership.role.code == "invest_mo":
            form.instance.organization = membership.organization
        messages.success(self.request, "Инвестплощадка создана.")
        response = super().form_valid(form)
        if flag_enabled(self.object.subsystem, "auto_extract", default=True):
            ensure_extract_for_site(self.object, reason="site_created", user=self.request.user)
        if flag_enabled(self.object.subsystem, "auto_fgistp", default=True):
            ensure_fgistp_for_site(self.object, reason="site_created", user=self.request.user)
        return response

class InvestSiteUpdateView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, UpdateView):
    model = InvestSite
    form_class = InvestSiteForm
    template_name = "invest/site_form.html"
    page_title = "Редактирование площадки"
    required_action = "change"

    def get_queryset(self):
        return sites_for_membership(self.get_membership())

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["membership"] = self.get_membership()
        return kwargs

    def get_success_url(self):
        return reverse("invest-site-detail", args=[self.object.pk])

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "geocode":
            self.object = self.get_object()
            form = self.get_form()
            if not form.is_valid():
                return self.form_invalid(form)
            site = form.save(commit=False)
            membership = self.get_membership()
            if membership.role.code == "invest_mo":
                site.organization = membership.organization
            try:
                lat, lon = geocode_address(site.address or site.name or site.cadastral_number)
            except YandexGeocodeError as exc:
                messages.error(request, str(exc))
                return self.form_invalid(form)
            site.latitude = lat
            site.longitude = lon
            site.save()
            form.save_m2m()
            self.object = site
            messages.success(request, "Координаты площадки обновлены через Яндекс Геокодер.")
            return redirect(self.get_success_url())
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        membership = self.get_membership()
        if membership.role.code == "invest_mo":
            form.instance.organization = membership.organization
        messages.success(self.request, "Площадка сохранена.")
        return super().form_valid(form)

class InvestSiteActionView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"
    action_service = None
    success_message = ""
    allow_booking_override = False

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        project = get_object_or_404(projects_for_membership(membership), pk=kwargs["project_pk"])
        site = get_object_or_404(sites_for_membership(membership), pk=kwargs["site_pk"])
        service_kwargs = {"project": project, "site": site, "user": request.user}
        if self.allow_booking_override:
            service_kwargs["override_completeness_gate"] = bool(
                request.POST.get("booking_override") and _can_admin_override(request.user, membership)
            )
        try:
            self.action_service(**service_kwargs)
            if flag_enabled(site.subsystem, "auto_smev"):
                auto_smev_enrich_site(site, user=request.user)
        except InvestBookingError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, self.success_message)
        return redirect(reverse("invest-site-detail", args=[site.pk]))

class InvestSiteBookView(InvestSiteActionView):
    action_service = staticmethod(book_site)
    success_message = "Площадка забронирована."
    allow_booking_override = True

class InvestSiteSelectView(InvestSiteActionView):
    action_service = staticmethod(select_site)
    success_message = "Площадка выбрана для проекта."

__all__ = [
    'InvestSiteListView',
    'InvestSiteCampaignView',
    'InvestSiteMapView',
    'InvestSiteCompareView',
    'InvestBookingsView',
    'InvestSiteDetailView',
    'InvestSiteCreateView',
    'InvestSiteUpdateView',
    'InvestSiteActionView',
    'InvestSiteBookView',
    'InvestSiteSelectView',
]

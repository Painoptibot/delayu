"""Экраны инвестконтура: ФГИС ТП."""

import json
from django.contrib import messages
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestFgistpDocument, InvestFgistpRecord
from delayu.services.access import user_can
from delayu.services.invest_fgistp import (
    InvestFgistpError,
    attach_fgistp_document,
    attach_fgistp_to_package,
    ensure_fgistp_for_site,
    fgistp_geometry_for_map,
    generate_mock_zones,
    import_fgistp_geometry,
    mark_fgistp_received,
    search_fgistp_documents,
    verify_fgistp,
)
from delayu.services.invest_scope import sites_for_membership
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
    _forbidden_with_message,
)

class InvestFgistpListView(InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestFgistpRecord
    template_name = "invest/fgistp_list.html"
    context_object_name = "records"
    page_title = "Сведения ФГИС ТП"
    paginate_by = 50

    def get_queryset(self):
        membership = self.get_membership()
        qs = (
            InvestFgistpRecord.objects.filter(
                subsystem=membership.subsystem, site__in=sites_for_membership(membership)
            )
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
        ctx["status_choices"] = InvestFgistpRecord.Status.choices
        ctx["filter_status"] = self.request.GET.get("status") or ""
        ctx["filter_org"] = self.request.GET.get("org") or ""
        from delayu.models import Organization

        ctx["orgs"] = Organization.objects.filter(subsystem=membership.subsystem).order_by("name")
        ctx["can_change"] = user_can(self.request.user, self.module_code, "change")
        return ctx

class InvestFgistpDetailView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestFgistpRecord
    template_name = "invest/fgistp_detail.html"
    context_object_name = "record"
    page_title = "Сведения ФГИС ТП"
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        membership = self.get_membership()
        return InvestFgistpRecord.objects.filter(
            subsystem=membership.subsystem,
            site__in=sites_for_membership(membership),
        ).select_related("site", "site__organization", "project")

    def get(self, request, *args, **kwargs):
        """If record id missing but catalog document exists — open document card (demo UX)."""
        try:
            self.object = self.get_object()
        except Http404:
            membership = self.get_membership()
            document = (
                InvestFgistpDocument.objects.filter(
                    Q(subsystem=membership.subsystem) | Q(subsystem__isnull=True),
                    is_active=True,
                    pk=kwargs.get("pk"),
                ).first()
            )
            if document:
                messages.info(
                    request,
                    "Открыт документ демо-каталога ФГИС ТП (это не карточка привязанных сведений).",
                )
                return redirect(reverse("invest-fgistp-document-detail", args=[document.pk]))
            raise
        context = self.get_context_data(object=self.object)
        return self.render_to_response(context)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = user_can(self.request.user, self.module_code, "change")
        geom = fgistp_geometry_for_map(self.object if self.object.geometry else None)
        ctx["fgistp_map"] = geom
        ctx["fgistp_map_json"] = json.dumps(geom, cls=DjangoJSONEncoder, ensure_ascii=False) if geom else "null"
        return ctx

    def post(self, request, *args, **kwargs):
        if not user_can(request.user, self.module_code, "change"):
            return _forbidden_with_message(request, "Недостаточно прав")
        self.object = self.get_object()
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "request":
                ensure_fgistp_for_site(
                    self.object.site,
                    reason="manual",
                    user=request.user,
                    project=self.object.project,
                    force=True,
                )
                messages.success(request, "Запрос сведений ФГИС ТП создан/обновлён.")
            elif action == "upload":
                uploaded = request.FILES.get("file")
                if not uploaded:
                    messages.error(request, "Выберите файл.")
                else:
                    mark_fgistp_received(self.object, user=request.user, uploaded_file=uploaded)
                    messages.success(request, "Файл загружен, статус: получены.")
            elif action == "mock":
                generate_mock_zones(self.object, user=request.user)
                messages.success(request, "Mock-зоны ФГИС ТП сгенерированы.")
            elif action == "import_geometry":
                uploaded = request.FILES.get("geometry_file")
                raw = request.POST.get("geometry_json") or ""
                if uploaded:
                    import_fgistp_geometry(
                        self.object,
                        raw=uploaded.read(),
                        filename=uploaded.name,
                        user=request.user,
                    )
                elif raw.strip():
                    import_fgistp_geometry(self.object, raw=raw, filename="inline.geojson", user=request.user)
                else:
                    raise InvestFgistpError("Укажите GeoJSON или файл")
                messages.success(request, "Геометрия импортирована.")
            elif action == "verify":
                verify_fgistp(self.object, user=request.user, attach=True)
                messages.success(request, "Сведения проверены и приложены к пакету (ИСОГД).")
            elif action == "attach":
                attach_fgistp_to_package(self.object, user=request.user)
                messages.success(request, "Сведения приложены к пакету.")
            else:
                messages.warning(request, "Неизвестное действие.")
        except InvestFgistpError as exc:
            messages.error(request, str(exc))
        return redirect(reverse("invest-fgistp-detail", args=[self.object.pk]))

class InvestSiteFgistpRequestView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        site = get_object_or_404(sites_for_membership(self.get_membership()), pk=kwargs["pk"])
        record = ensure_fgistp_for_site(site, reason="manual_site", user=request.user, force=True)
        messages.success(request, "Запрос сведений ФГИС ТП создан.")
        if record:
            return redirect(reverse("invest-fgistp-detail", args=[record.pk]))
        return redirect(reverse("invest-site-detail", args=[site.pk]))

class InvestFgistpSearchView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/fgistp_search.html"
    page_title = "Поиск документов ФГИС ТП"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        q = (self.request.GET.get("q") or "").strip()
        level = (self.request.GET.get("level") or "").strip()
        site_id = (self.request.GET.get("site") or "").strip()
        results = []
        if q or self.request.GET.get("show_all"):
            results = search_fgistp_documents(subsystem=membership.subsystem, q=q, level=level)
        ctx["q"] = q
        ctx["filter_level"] = level
        ctx["level_choices"] = InvestFgistpDocument.Level.choices
        ctx["results"] = results
        ctx["can_change"] = user_can(self.request.user, self.module_code, "change")
        ctx["sites"] = sites_for_membership(membership).select_related("organization").order_by("cadastral_number")
        ctx["preselected_site"] = None
        if site_id.isdigit():
            ctx["preselected_site"] = sites_for_membership(membership).filter(pk=int(site_id)).first()
        ctx["demo_catalog_notice"] = True
        return ctx

class InvestFgistpDocumentDetailView(InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestFgistpDocument
    template_name = "invest/fgistp_document_detail.html"
    context_object_name = "document"
    page_title = "Документ ФГИС ТП"

    def get_queryset(self):
        membership = self.get_membership()
        return InvestFgistpDocument.objects.filter(
            Q(subsystem=membership.subsystem) | Q(subsystem__isnull=True),
            is_active=True,
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        ctx["can_change"] = user_can(self.request.user, self.module_code, "change")
        ctx["sites"] = sites_for_membership(membership).select_related("organization").order_by("cadastral_number")
        site_id = (self.request.GET.get("site") or "").strip()
        ctx["preselected_site"] = None
        if site_id.isdigit():
            ctx["preselected_site"] = sites_for_membership(membership).filter(pk=int(site_id)).first()
        geom = None
        if self.object.geometry:
            from delayu.services.invest_extracts import geojson_ring_to_yandex_coords

            coords = geojson_ring_to_yandex_coords(self.object.geometry)
            if len(coords) >= 3:
                geom = {"coords": coords, "name": self.object.title}
        ctx["doc_map"] = geom
        ctx["doc_map_json"] = json.dumps(geom, cls=DjangoJSONEncoder, ensure_ascii=False) if geom else "null"
        return ctx

class InvestFgistpDocumentAttachView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        document = get_object_or_404(
            InvestFgistpDocument.objects.filter(
                Q(subsystem=membership.subsystem) | Q(subsystem__isnull=True),
                is_active=True,
            ),
            pk=kwargs["pk"],
        )
        site_id = (request.POST.get("site_id") or "").strip()
        if not site_id.isdigit():
            messages.error(request, "Выберите площадку для привязки.")
            return redirect(reverse("invest-fgistp-document-detail", args=[document.pk]))
        site = get_object_or_404(sites_for_membership(membership), pk=int(site_id))
        try:
            record = attach_fgistp_document(document=document, site=site, user=request.user)
        except InvestFgistpError as exc:
            messages.error(request, str(exc))
            return redirect(f"{reverse('invest-fgistp-search')}?q={site.cadastral_number}&site={site.pk}")
        messages.success(request, f"Документ привязан к площадке {site.cadastral_number}.")
        return redirect(reverse("invest-fgistp-detail", args=[record.pk]))

__all__ = [
    'InvestFgistpListView',
    'InvestFgistpDetailView',
    'InvestSiteFgistpRequestView',
    'InvestFgistpSearchView',
    'InvestFgistpDocumentDetailView',
    'InvestFgistpDocumentAttachView',
]

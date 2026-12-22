"""Экраны инвестконтура: СМЭВ."""

import re
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestSmevRequest
from delayu.services.invest_flags import ensure_automation_config
from delayu.services.invest_scope import sites_for_membership
from delayu.services.invest_smev import (
    InvestSmevError,
    apply_smev_response,
    batch_smev_requests,
    build_smev_report,
    emulate_gateway_response,
    render_smev_protocol_pdf,
    request_contour_check,
    request_smev_fill,
    user_can_apply_live,
)
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
)

class InvestSiteSmevBatchView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    """Создаёт mock-запросы СМЭВ для списка кадастровых номеров."""

    required_action = "change"

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        raw_numbers = request.POST.get("cadastral_numbers") or request.POST.get("cadastral_numbers[]") or ""
        requested = [item.strip() for item in re.split(r"[\s,;]+", raw_numbers) if item.strip()]
        if not requested:
            messages.warning(request, "СМЭВ batch: укажите хотя бы один кадастровый номер.")
            return redirect(reverse("invest-sites"))

        sites = list(
            sites_for_membership(membership)
            .filter(cadastral_number__in=requested)
            .select_related("organization")
        )
        summary = batch_smev_requests(sites=sites, user=request.user)
        missing_count = max(0, len(set(requested)) - len({site.cadastral_number for site in sites}))
        messages.success(
            request,
            f"СМЭВ batch {summary['batch_id']}: создано {summary['total']}, "
            f"готово {summary['done']}, ожидает {summary['pending']}, ошибок {summary['error']}; "
            f"пропущено кадастров: {missing_count}.",
        )
        return redirect(f"{reverse('invest-smev-console')}?batch_id={summary['batch_id']}&correlation_id={summary['correlation_id']}")

class InvestSiteSmevRequestView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    """Тестовый запрос СМЭВ по площадке."""

    required_action = "change"

    def post(self, request, *args, **kwargs):
        site = get_object_or_404(sites_for_membership(self.get_membership()), pk=kwargs["pk"])
        service = request.POST.get("service") or InvestSmevRequest.Service.EGRN
        req = request_smev_fill(site=site, user=request.user, service=service)
        if req.status == InvestSmevRequest.Status.LIVE_PENDING:
            messages.info(request, f"СМЭВ live ({req.get_service_display()}): запрос ожидает ответа шлюза.")
        else:
            messages.success(
                request,
                f"Тестовый СМЭВ ({req.get_service_display()}): ответ получен. Можно применить к карточке.",
            )
        return redirect(reverse("invest-site-detail", args=[site.pk]))

class InvestSiteSmevContourView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        site = get_object_or_404(sites_for_membership(self.get_membership()), pk=kwargs["pk"])
        created = request_contour_check(site=site, user=request.user)
        messages.success(request, f"Контурная проверка СМЭВ: создано запросов {len(created)}.")
        return redirect(reverse("invest-site-detail", args=[site.pk]))

class InvestSiteSmevEmulateView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        site = get_object_or_404(sites_for_membership(self.get_membership()), pk=kwargs["pk"])
        smev_req = get_object_or_404(InvestSmevRequest, pk=kwargs["request_pk"], site=site)
        emulate_gateway_response(smev_req, actor=request.user)
        messages.success(request, "Эмулятор шлюза: ответ получен.")
        return redirect(reverse("invest-site-detail", args=[site.pk]))

class InvestSiteSmevApplyView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        site = get_object_or_404(sites_for_membership(membership), pk=kwargs["pk"])
        smev_req = get_object_or_404(InvestSmevRequest, pk=kwargs["request_pk"], site=site)
        if not smev_req.is_mock and not user_can_apply_live(user=request.user, membership=membership):
            return HttpResponseForbidden("Live-применение доступно только invest_admin / superuser")
        fields = request.POST.getlist("fields") or None
        rejected = request.POST.getlist("rejected_fields") or None
        try:
            apply_smev_response(
                request=smev_req,
                user=request.user,
                fields=fields,
                rejected_fields=rejected,
            )
        except InvestSmevError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Данные тестового СМЭВ применены к карточке площадки.")
        return redirect(reverse("invest-site-detail", args=[site.pk]))

class InvestSmevConsoleView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/smev_console.html"
    page_title = "СМЭВ — операторский пульт"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        qs = InvestSmevRequest.objects.filter(subsystem=membership.subsystem).select_related(
            "site", "site__organization", "created_by"
        )
        status = self.request.GET.get("status") or ""
        service = self.request.GET.get("service") or ""
        org = self.request.GET.get("org") or ""
        batch_id = self.request.GET.get("batch_id") or ""
        correlation_id = self.request.GET.get("correlation_id") or ""
        if status:
            qs = qs.filter(status=status)
        if service:
            qs = qs.filter(service=service)
        if org:
            qs = qs.filter(site__organization_id=org)
        if correlation_id:
            qs = qs.filter(correlation_id=correlation_id)
        elif batch_id:
            qs = qs.filter(correlation_id__icontains=batch_id)
        flags = ensure_automation_config(membership.subsystem).get_flags()
        ctx["smev_mode_label"] = "Live" if flags.get("smev_live") and not flags.get("smev_mock") else "Sandbox"
        ctx["requests"] = qs.order_by("-created_at")[:200]
        ctx["status_choices"] = InvestSmevRequest.Status.choices
        ctx["service_choices"] = InvestSmevRequest.Service.choices
        ctx["orgs"] = membership.subsystem.organizations.order_by("name")
        ctx["filter_status"] = status
        ctx["filter_service"] = service
        ctx["filter_org"] = org
        ctx["batch_id"] = batch_id
        ctx["correlation_id"] = correlation_id
        return ctx

class InvestSmevReportView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/smev_report.html"
    page_title = "СМЭВ — отчёт"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["report"] = build_smev_report(subsystem=self.get_subsystem(), days=7)
        return ctx

class InvestSmevProtocolView(InvestSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, *args, **kwargs):
        membership = self.get_membership()
        smev_req = get_object_or_404(
            InvestSmevRequest.objects.filter(subsystem=membership.subsystem),
            pk=kwargs["pk"],
        )
        return render_smev_protocol_pdf(smev_req)

__all__ = [
    'InvestSiteSmevBatchView',
    'InvestSiteSmevRequestView',
    'InvestSiteSmevContourView',
    'InvestSiteSmevEmulateView',
    'InvestSiteSmevApplyView',
    'InvestSmevConsoleView',
    'InvestSmevReportView',
    'InvestSmevProtocolView',
]

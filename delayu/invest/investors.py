"""Экраны инвестконтура: инвесторы, проверка и дубли."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestInvestor
from delayu.services.access import user_can
from delayu.services.invest_dedup import ignore_duplicate_pair, suspected_duplicate_pairs
from delayu.services.invest_opendata import (
    run_investor_verification,
    run_project_verification,
    run_site_verification,
)
from delayu.services.invest_opendata.orchestrator import InvestOpenDataError
from delayu.services.invest_flags import ensure_automation_config
from delayu.services.invest_scope import projects_for_membership, sites_for_membership
from delayu.services.scope import is_platform_admin
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
    _with_opendata_context,
)

class InvestInvestorListView(InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestInvestor
    template_name = "invest/investors_list.html"
    context_object_name = "investors"
    page_title = "Юрлица инвесторов"
    paginate_by = 25

    def get_queryset(self):
        return (
            InvestInvestor.objects.filter(subsystem=self.get_subsystem())
            .prefetch_related("projects")
            .order_by("name")
        )

class InvestInvestorDetailView(InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestInvestor
    template_name = "invest/investor_detail.html"
    context_object_name = "investor"
    page_title = "Юрлицо инвестора"

    def get_queryset(self):
        return InvestInvestor.objects.filter(subsystem=self.get_subsystem())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        ctx["projects"] = projects_for_membership(membership).filter(investor_entity=self.object)
        _with_opendata_context(
            ctx,
            entity=self.object,
            verify_url=reverse("invest-verification-investor", args=[self.object.pk]),
            can_verify=user_can(self.request.user, self.module_code, "change"),
        )
        return ctx

class InvestVerificationInvestorView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        investor = get_object_or_404(
            InvestInvestor.objects.filter(subsystem=self.get_subsystem()),
            pk=kwargs["pk"],
        )
        try:
            run = run_investor_verification(investor, user=request.user)
            messages.success(
                request,
                f"Проверка открытых данных завершена: жёстких {(run.summary or {}).get('hard_count', 0)}.",
            )
        except InvestOpenDataError as exc:
            messages.error(request, str(exc))
        return redirect(reverse("invest-investor-detail", args=[investor.pk]) + "#opendata-results")

class InvestVerificationProjectView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["pk"])
        try:
            run = run_project_verification(project, user=request.user)
            messages.success(
                request,
                f"Проверка открытых данных завершена: жёстких {(run.summary or {}).get('hard_count', 0)}.",
            )
        except InvestOpenDataError as exc:
            messages.error(request, str(exc))
        return redirect(reverse("invest-project-detail", args=[project.pk]) + "#opendata-results")

class InvestVerificationSiteView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        site = get_object_or_404(sites_for_membership(self.get_membership()), pk=kwargs["pk"])
        try:
            run = run_site_verification(site, user=request.user)
            messages.success(
                request,
                f"Проверка площадки по открытым данным: жёстких {(run.summary or {}).get('hard_count', 0)}.",
            )
        except InvestOpenDataError as exc:
            messages.error(request, str(exc))
        return redirect(reverse("invest-site-detail", args=[site.pk]) + "#opendata-results")

class InvestOpenDataCatalogView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/opendata_catalog.html"
    page_title = "Открытые данные"

    def get_context_data(self, **kwargs):
        from delayu.services.invest_opendata import catalog_rows
        from delayu.models_invest import InvestVerificationRun

        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        flags = ensure_automation_config(membership.subsystem).get_flags()
        ctx["sources"] = catalog_rows()
        ctx["opendata_live"] = bool(flags.get("opendata_live") and not flags.get("opendata_mock", True))
        ctx["can_manage_flags"] = user_can(self.request.user, self.module_code, "change") and (
            getattr(membership.role, "code", "") == "invest_admin"
            or is_platform_admin(self.request.user)
        )
        ctx["recent_runs"] = (
            InvestVerificationRun.objects.filter(subsystem=membership.subsystem)
            .select_related("project", "investor", "site")
            .order_by("-created_at")[:20]
        )
        return ctx

class InvestDedupeView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/dedupe.html"
    page_title = "Дедупликация проектов"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["pairs"] = suspected_duplicate_pairs(self.get_subsystem())
        ctx["can_change_dedupe"] = user_can(self.request.user, self.module_code, "change")
        return ctx

class InvestDedupeIgnoreView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        projects = projects_for_membership(membership)
        left = get_object_or_404(projects, pk=request.POST.get("left_id"))
        right = get_object_or_404(projects, pk=request.POST.get("right_id"))
        ignore_duplicate_pair(left, right)
        messages.success(request, "Пара дублей скрыта.")
        return redirect(reverse("invest-dedupe"))

__all__ = [
    'InvestInvestorListView',
    'InvestInvestorDetailView',
    'InvestVerificationInvestorView',
    'InvestVerificationProjectView',
    'InvestVerificationSiteView',
    'InvestOpenDataCatalogView',
    'InvestDedupeView',
    'InvestDedupeIgnoreView',
]

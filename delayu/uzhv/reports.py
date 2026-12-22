"""Экраны АИС УЖВ: отчёты."""

from datetime import date
from django.views import View
from django.views.generic import TemplateView
from delayu.mixins import ModulePermissionMixin
from delayu.services.uzhv_export import http_export_report
from delayu.models_uzhv import HousingAppeal, HousingContract
from delayu.services.uzhv_reports import REPORT_BUILDERS
from delayu.uzhv.base import UzhvSubsystemMixin

class UzhvReportsHubView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    module_code = "U03"
    template_name = "platform/uzhv/reports.html"
    page_title = "Отчёты УЖВ"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["reports"] = [
            {"code": code, "title": meta[0], "period": meta[2]}
            for code, meta in REPORT_BUILDERS.items()
        ]
        sub = self.get_subsystem()
        ctx["appeal_years"] = [
            item.year
            for item in HousingAppeal.objects.filter(subsystem=sub).dates("received_at", "year")
        ]
        ctx["contract_years"] = [
            item.year
            for item in HousingContract.objects.filter(subsystem=sub).dates("signed_at", "year")
        ]
        return ctx

class UzhvReportExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    module_code = "U03"

    def get(self, request, code, fmt="csv"):
        if code not in REPORT_BUILDERS:
            from django.http import Http404

            raise Http404
        sub = self.get_subsystem()
        period_start = period_end = None
        meta = REPORT_BUILDERS[code]
        if meta[2]:
            ps = request.GET.get("from")
            pe = request.GET.get("to")
            if ps:
                period_start = date.fromisoformat(ps)
            if pe:
                period_end = date.fromisoformat(pe)
        fmt = (fmt or "csv").lower()
        if fmt not in ("csv", "xlsx", "pdf", "docx"):
            from django.http import Http404

            raise Http404
        return http_export_report(
            code=code,
            subsystem=sub,
            fmt=fmt,
            period_start=period_start,
            period_end=period_end,
            user=request.user,
        )

__all__ = [
    'UzhvReportsHubView',
    'UzhvReportExportView',
]

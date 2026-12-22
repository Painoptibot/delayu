"""P18. Бюджетный учёт: проводки за период, обороты по счетам, выгрузки в 1С и уведомления об уточнении."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect
from django.utils.dateparse import parse_date
from django.views.generic import TemplateView

from delayu.models_property_budget import BudgetExport, BudgetPosting
from delayu.property.casework import CaseworkView, document_response, xlsx_response
from delayu.services import property_budget as svc


class BudgetView(CaseworkView, TemplateView):
    module_code = "P18"
    template_name = "property/budget.html"
    page_title = "Бюджетный учёт"

    def period(self, data):
        start, end = svc.default_period()
        start = parse_date(data.get("start") or "") or start
        end = parse_date(data.get("end") or "") or end
        return start, end

    def get(self, request, *args, **kwargs):
        subsystem = self.get_subsystem()
        if request.GET.get("download"):
            export = get_object_or_404(BudgetExport, subsystem=subsystem, pk=request.GET["download"])
            if export.document_id:
                return document_response(export.document)
        start, end = self.period(request.GET)
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.postings_xlsx(svc.postings(subsystem, start, end)), f"provodki_{end:%Y%m%d}.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("change")
        subsystem = self.get_subsystem()
        start, end = self.period(request.POST)
        action = request.POST.get("action")
        try:
            if action == "build":
                result = svc.build(subsystem, start, end)
                details = ", ".join(f"{k.lower()}: {v}" for k, v in result["by_operation"].items())
                messages.success(request, f"Сформировано проводок: {result['total']}" + (f" ({details})" if details else "")
                                 + ". Ранее сформированные не дублируются.")
            elif action == "onec":
                export = svc.export_1c(subsystem, start, end, user=request.user)
                messages.success(request, f"Бухгалтерская справка № {export.number}: {export.count} проводок.")
            elif action == "uuvp":
                export = svc.export_uuvp(subsystem, start, end, user=request.user)
                messages.success(request, f"Уведомления об уточнении № {export.number}: {export.count}.")
        except svc.BudgetError as exc:
            messages.error(request, str(exc))
        return redirect(f"{request.path}?start={start:%Y-%m-%d}&end={end:%Y-%m-%d}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        start, end = self.period(self.request.GET)
        qs = svc.postings(subsystem, start, end)
        page = Paginator(qs, 100).get_page(self.request.GET.get("page"))
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            start=start, end=end, page_obj=page, paginator=page.paginator, is_paginated=page.has_other_pages(),
            postings=page.object_list, turnover=svc.turnover(subsystem, start, end),
            not_exported=qs.filter(export__isnull=True).count(),
            clarifications=len(svc.clarifications(subsystem, start, end)),
            exports=BudgetExport.objects.filter(subsystem=subsystem)[:10], query_string=query.urlencode(),
            operations=BudgetPosting.Operation.choices, can_change=self.can("change"),
        )
        return ctx

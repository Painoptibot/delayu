"""Перечень объектов по ст. 378.2 НК РФ: загрузка регионального перечня и сверка с реестром."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.generic import TemplateView

from delayu.models_property_special import TaxListImport
from delayu.property.casework import CaseworkView, xlsx_response
from delayu.services import property_taxlist as svc

MAX_FILE = 20 * 1024 * 1024


class TaxListView(CaseworkView, TemplateView):
    module_code = "P18"
    template_name = "property/taxlist.html"
    page_title = "Перечень по ст. 378.2 НК РФ"

    def imports(self):
        return TaxListImport.objects.filter(subsystem=self.get_subsystem())

    def get(self, request, *args, **kwargs):
        if request.GET.get("export"):
            source = get_object_or_404(self.imports(), pk=request.GET["export"])
            return xlsx_response(svc.report_xlsx(source), f"perechen_378_2_{source.year}.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("change")
        upload = request.FILES.get("file")
        year = request.POST.get("year", "")
        if upload is None or upload.size > MAX_FILE or not year.isdigit():
            messages.error(request, "Укажите год и приложите файл перечня (XLSX или CSV, до 20 МБ).")
            return redirect("property-taxlist")
        try:
            source = svc.load(self.get_subsystem(), year=int(year), act=request.POST.get("act", "").strip(),
                              content=upload.read(), filename=upload.name, user=request.user)
        except svc.TaxListError as exc:
            messages.error(request, str(exc))
            return redirect("property-taxlist")
        messages.success(request, f"Перечень на {source.year} год: строк {source.total}, муниципальных объектов {source.matched}.")
        return redirect(f"{request.path}?show={source.pk}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        imports = list(self.imports()[:10])
        current = next((i for i in imports if str(i.pk) == self.request.GET.get("show")), imports[0] if imports else None)
        ctx.update(imports=imports, current=current, next_year=timezone.localdate().year + 1,
                   matched=current.entries.filter(object__isnull=False).select_related("object", "object__holder")[:500]
                   if current else [],
                   can_change=self.can("change"))
        return ctx

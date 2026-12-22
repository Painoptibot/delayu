"""Экраны инвестконтура: импорт."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, ListView
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestImportBatch, InvestImportRow
from delayu.services.invest_import import apply_row, parse_mo_file, skip_row
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestImportRoleMixin,
    _import_batches_for_membership,
)

class InvestImportListView(InvestImportRoleMixin, InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestImportBatch
    template_name = "invest/import_list.html"
    context_object_name = "batches"
    page_title = "Импорт данных МО"
    paginate_by = 25
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        return _import_batches_for_membership(self.get_membership()).order_by("-created_at")

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        upload = request.FILES.get("file")
        if not upload:
            messages.error(request, "Выберите CSV-файл для импорта.")
            return redirect(reverse("invest-imports"))

        batch = parse_mo_file(upload, subsystem=membership.subsystem, organization=membership.organization)
        messages.success(request, "Файл загружен. Проверьте строки перед применением.")
        return redirect(reverse("invest-import-detail", args=[batch.pk]))

class InvestImportDetailView(InvestImportRoleMixin, InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestImportBatch
    template_name = "invest/import_detail.html"
    context_object_name = "batch"
    page_title = "Пакет импорта"

    def get_queryset(self):
        return _import_batches_for_membership(self.get_membership())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["rows"] = self.object.rows.select_related("target_project", "target_site").order_by("row_number")
        return ctx

class InvestImportRowActionView(InvestImportRoleMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    action = ""

    def post(self, request, *args, **kwargs):
        batch = get_object_or_404(_import_batches_for_membership(self.get_membership()), pk=kwargs["batch_pk"])
        row = get_object_or_404(batch.rows, pk=kwargs["row_pk"])
        try:
            if self.action == "apply":
                apply_row(row, user=request.user)
                messages.success(request, "Строка применена.")
            else:
                skip_row(row)
                messages.success(request, "Строка пропущена.")
        except ValueError as exc:
            messages.error(request, str(exc))

        if not batch.rows.filter(resolution=InvestImportRow.Resolution.PENDING).exists():
            batch.status = InvestImportBatch.Status.DONE
            batch.save(update_fields=["status"])
        return redirect(reverse("invest-import-detail", args=[batch.pk]))

class InvestImportRowApplyView(InvestImportRowActionView):
    action = "apply"

class InvestImportRowSkipView(InvestImportRowActionView):
    action = "skip"

__all__ = [
    'InvestImportListView',
    'InvestImportDetailView',
    'InvestImportRowActionView',
    'InvestImportRowApplyView',
    'InvestImportRowSkipView',
]

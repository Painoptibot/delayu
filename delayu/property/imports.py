"""Импорт объектов реестра из XLSX с предпросмотром."""

from django import forms
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import FormView, TemplateView

from delayu.models_property import PropertyImportBatch
from delayu.property.forms import style_fields
from delayu.property.registry import PropertyView
from delayu.services.property_import import apply_batch, build_preview, template_xlsx

MAX_IMPORT_BYTES = 20 * 1024 * 1024


class ImportUploadForm(forms.Form):
    file = forms.FileField(label="Файл XLSX")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.fields["file"].widget.attrs["accept"] = ".xlsx"

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Нужен файл Excel в формате .xlsx.")
        if upload.size > MAX_IMPORT_BYTES:
            raise forms.ValidationError("Файл больше 20 МБ — разбейте его на части.")
        return upload


class ImportListView(PropertyView, FormView):
    template_name = "property/import_list.html"
    form_class = ImportUploadForm
    required_action = "create"
    page_title = "Импорт объектов из XLSX"

    def form_valid(self, form):
        upload = form.cleaned_data["file"]
        try:
            batch = build_preview(self.get_subsystem(), upload.read(), upload.name, self.request.user)
        except Exception as exc:  # noqa: BLE001 — повреждённый файл не должен ронять страницу
            form.add_error("file", f"Не удалось прочитать файл: {exc}")
            return self.form_invalid(form)
        return redirect("property-import-detail", pk=batch.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["batches"] = PropertyImportBatch.objects.filter(subsystem=self.get_subsystem())[:30]
        return ctx


class ImportTemplateView(PropertyView, TemplateView):
    required_action = "create"

    def get(self, request, *args, **kwargs):
        response = HttpResponse(
            template_xlsx(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = 'attachment; filename="shablon_importa_reestra.xlsx"'
        return response


class ImportDetailView(PropertyView, TemplateView):
    template_name = "property/import_detail.html"
    required_action = "create"

    def get_batch(self):
        return get_object_or_404(PropertyImportBatch, pk=self.kwargs["pk"], subsystem=self.get_subsystem())

    def post(self, request, *args, **kwargs):
        batch = self.get_batch()
        if request.POST.get("action") == "cancel":
            if batch.status == PropertyImportBatch.Status.PREVIEW:
                batch.status = PropertyImportBatch.Status.CANCELLED
                batch.save(update_fields=["status"])
            messages.info(request, "Импорт отменён.")
            return redirect("property-import")
        selected = {int(x) for x in request.POST.getlist("rows") if x.isdigit()}
        if not selected:
            messages.error(request, "Не выбрано ни одной строки.")
            return redirect("property-import-detail", pk=batch.pk)
        try:
            count = apply_batch(batch, selected, request.user)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("property-import-detail", pk=batch.pk)
        messages.success(request, f"В реестр включено объектов: {count}.")
        return redirect("property-import-detail", pk=batch.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        batch = self.get_batch()
        only = self.request.GET.get("only", "")
        rows = batch.rows
        if only == "errors":
            rows = [r for r in rows if r["errors"]]
        elif only == "ok":
            rows = [r for r in rows if not r["errors"]]
        ctx.update(
            batch=batch,
            rows=rows[:2000],
            truncated=len(rows) > 2000,
            only=only,
            page_title=f"Импорт: {batch.file_name}",
            is_preview=batch.status == PropertyImportBatch.Status.PREVIEW,
        )
        return ctx

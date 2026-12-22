"""Раздел «Документы»: постановления из АИС МПА, реквизиты и привязки."""

from datetime import datetime

from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import redirect
from django.urls import reverse
from django.views.generic import DetailView, ListView

from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import UzhvMpaDocument, UzhvMpaDocumentFile
from delayu.services.access import get_membership_or_403
from delayu.services.uzhv_mpa import bindings_for_documents, without_emergency_decrees
from delayu.uzhv.base import UzhvSubsystemMixin


def _documents_for_request(request, qs):
    membership = get_membership_or_403(request)
    if getattr(membership.role, "code", "") == "uzhv_inspector":
        return without_emergency_decrees(qs, membership.subsystem)
    return qs


def _status_param(request) -> str:
    if "status" in request.GET:
        return request.GET.get("status") or ""
    return ""


class UzhvDocumentsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    module_code = "U05"
    template_name = "platform/uzhv/documents_list.html"
    page_title = "Документы"
    context_object_name = "documents"
    paginate_by = 25

    def get_queryset(self):
        qs = _documents_for_request(
            self.request,
            UzhvMpaDocument.objects.filter(subsystem=self.get_subsystem()).annotate(
                file_count=Count("files")
            ),
        )
        status = _status_param(self.request)
        if status in dict(UzhvMpaDocument.Status.choices):
            qs = qs.filter(status=status)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            query = Q(act_number__icontains=q) | Q(title__icontains=q)
            parsed = _parse_date(q)
            if parsed:
                query |= Q(act_date=parsed)
            qs = qs.filter(query)
        return qs.order_by("-act_date", "act_number")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        page = ctx.get("page_obj")
        visible = list(page.object_list if page is not None else self.object_list)
        counts = bindings_for_documents(self.get_subsystem(), visible)
        first_file = {}
        for row in UzhvMpaDocumentFile.objects.filter(
            document_id__in=[doc.pk for doc in visible]
        ).order_by("pk"):
            first_file.setdefault(row.document_id, row)
        for doc in visible:
            row = counts.get(doc.pk) or {}
            doc.building_count = row.get("building_count", 0)
            doc.contract_count = row.get("contract_count", 0)
            doc.list_file = first_file.get(doc.pk)
        ctx["status_choices"] = UzhvMpaDocument.Status.choices
        ctx["filter_status"] = _status_param(self.request)
        ctx["page_card_class"] = "uzhv-doc-page"
        return ctx


class UzhvDocumentDetailView(UzhvSubsystemMixin, ModulePermissionMixin, DetailView):
    module_code = "U05"
    template_name = "platform/uzhv/document_detail.html"
    context_object_name = "document"
    page_title = "Документ"

    def get_queryset(self):
        return _documents_for_request(
            self.request,
            UzhvMpaDocument.objects.filter(subsystem=self.get_subsystem()).prefetch_related(
                "files"
            ),
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = str(self.object)
        ctx["bindings"] = bindings_for_documents(
            self.get_subsystem(), [self.object], with_rows=True
        ).get(self.object.pk)
        buildings = (ctx["bindings"] or {}).get("buildings") or []
        if len(buildings) == 1:
            from delayu.services.uzhv_fund_hub import receive_document

            receive_document(buildings[0], self.object)
        ctx["file_rows"] = list(self.object.files.all())
        return ctx

    def post(self, request, pk):
        document = self.get_object()
        messages.info(
            request,
            "Загрузка из АИС МПА возможна, но сейчас не выполняется. Файл не запрашивался.",
        )
        return redirect(reverse("uzhv-document-detail", args=[document.pk]) + "?mpa=later")


def _parse_date(value: str):
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None

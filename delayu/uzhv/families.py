"""Экраны АИС УЖВ: молодые семьи и дети-сироты."""

from datetime import date
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import (
    HousingQueueCase,
    MunicipalPremise,
    OrphanHousingRecord,
    YoungFamilyRecord,
)
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvYoungFamilyModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        record = get_object_or_404(
            YoungFamilyRecord.objects.select_related("case", "case__citizen"),
            case_id=pk,
            case__subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_young_family_modal.html",
            {
                "record": record,
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvOrphanModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        record = get_object_or_404(
            OrphanHousingRecord.objects.select_related("case", "case__citizen"),
            case_id=pk,
            case__subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_orphan_modal.html",
            {
                "record": record,
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvYoungFamiliesListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/young_families_list.html"
    page_title = "Молодые семьи"
    context_object_name = "records"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = (
            YoungFamilyRecord.objects.filter(case__subsystem=sub)
            .select_related("case", "case__citizen", "case__assignee")
        )
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(case__case_number__icontains=q)
                | Q(case__citizen__last_name__icontains=q)
                | Q(case__citizen__first_name__icontains=q)
                | Q(spouse_last_name__icontains=q)
            )
        program = self.request.GET.get("program")
        if program in dict(YoungFamilyRecord.Program.choices):
            qs = qs.filter(program=program)
        if self.request.GET.get("meets") == "1":
            qs = qs.filter(meets_criteria=True)
        elif self.request.GET.get("meets") == "0":
            qs = qs.filter(meets_criteria=False)
        return qs.order_by("-case__registered_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "young_families"
        ctx["bulk_status_choices"] = []
        ctx["bulk_show_meets"] = True
        ctx["bulk_program_choices"] = YoungFamilyRecord.Program.choices
        ctx["program_choices"] = YoungFamilyRecord.Program.choices
        ctx["filter_program"] = self.request.GET.get("program", "")
        ctx["filter_meets"] = self.request.GET.get("meets", "")
        return ctx

class UzhvYoungFamilyEditView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/young_family_form.html"
    page_title = "Молодая семья"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        case = get_object_or_404(
            HousingQueueCase,
            pk=self.kwargs["pk"],
            subsystem=sub,
            category=HousingQueueCase.Category.YOUNG_FAMILY,
        )
        record, _ = YoungFamilyRecord.objects.get_or_create(case=case)
        ctx["case"] = case
        ctx["record"] = record
        ctx["program_choices"] = YoungFamilyRecord.Program.choices
        ctx["document_codes"] = [
            ("uzhv_young_family_certificate", "Справка для списка"),
        ]
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        case = get_object_or_404(
            HousingQueueCase,
            pk=pk,
            subsystem=sub,
            category=HousingQueueCase.Category.YOUNG_FAMILY,
        )
        record, _ = YoungFamilyRecord.objects.get_or_create(case=case)
        action = request.POST.get("action", "save")
        if action == "check_criteria":
            from delayu.services.uzhv_young_family import check_young_family_criteria

            result = check_young_family_criteria(record)
            record.meets_criteria = result.meets
            record.criteria_notes = result.notes
            record.criteria_checked_at = timezone.now()
            record.save(
                update_fields=["meets_criteria", "criteria_notes", "criteria_checked_at"]
            )
            messages.success(request, result.notes)
            return redirect("uzhv-young-family-edit", pk=case.pk)

        record.spouse_last_name = request.POST.get("spouse_last_name", "")
        record.spouse_first_name = request.POST.get("spouse_first_name", "")
        record.spouse_middle_name = request.POST.get("spouse_middle_name", "")
        record.children_count = int(request.POST.get("children_count") or 0)
        record.program = request.POST.get("program") or YoungFamilyRecord.Program.JSK
        record.meets_criteria = request.POST.get("meets_criteria") == "1"
        record.notes = request.POST.get("notes", "")
        md = request.POST.get("marriage_date")
        if md:
            record.marriage_date = date.fromisoformat(md)
        sbd = request.POST.get("spouse_birth_date")
        record.spouse_birth_date = date.fromisoformat(sbd) if sbd else None
        record.save()
        messages.success(request, "Данные молодой семьи сохранены")
        return redirect("uzhv-young-families")

class UzhvOrphansListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/orphans_list.html"
    page_title = "Дети-сироты"
    context_object_name = "records"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = (
            OrphanHousingRecord.objects.filter(case__subsystem=sub)
            .select_related("case", "case__citizen", "case__assignee")
        )
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(case__case_number__icontains=q)
                | Q(case__citizen__last_name__icontains=q)
                | Q(mintrud_decision_number__icontains=q)
            )
        status = self.request.GET.get("status")
        if status in dict(OrphanHousingRecord.HousingStatus.choices):
            qs = qs.filter(housing_status=status)
        if self.request.GET.get("has_decision") == "1":
            qs = qs.filter(mintrud_decision_date__isnull=False)
        return qs.order_by("-case__registered_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "orphans"
        ctx["bulk_status_choices"] = OrphanHousingRecord.HousingStatus.choices
        ctx["status_choices"] = OrphanHousingRecord.HousingStatus.choices
        ctx["filter_status"] = self.request.GET.get("status", "")
        ctx["filter_has_decision"] = self.request.GET.get("has_decision", "")
        return ctx

class UzhvOrphanEditView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/orphan_form.html"
    page_title = "Дети-сироты"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        case = get_object_or_404(
            HousingQueueCase,
            pk=self.kwargs["pk"],
            subsystem=sub,
            category=HousingQueueCase.Category.ORPHAN,
        )
        record, _ = OrphanHousingRecord.objects.get_or_create(case=case)
        ctx["case"] = case
        ctx["record"] = record
        ctx["status_choices"] = OrphanHousingRecord.HousingStatus.choices
        ctx["premise_choices"] = MunicipalPremise.objects.filter(
            building__subsystem=sub, specialized_orphan=True
        ).select_related("building")
        ctx["document_codes"] = [
            ("uzhv_orphan_resolution_draft", "Проект постановления"),
            ("uzhv_orphan_package_cover", "Сопроводительный лист"),
        ]
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        case = get_object_or_404(
            HousingQueueCase,
            pk=pk,
            subsystem=sub,
            category=HousingQueueCase.Category.ORPHAN,
        )
        record, _ = OrphanHousingRecord.objects.get_or_create(case=case)
        record.mintrud_decision_number = request.POST.get("mintrud_decision_number", "")
        record.housing_status = request.POST.get("housing_status") or record.housing_status
        record.notes = request.POST.get("notes", "")
        dd = request.POST.get("mintrud_decision_date")
        record.mintrud_decision_date = date.fromisoformat(dd) if dd else None
        premise_id = request.POST.get("assigned_premise")
        record.assigned_premise_id = int(premise_id) if premise_id else None
        record.save()
        from delayu.services.uzhv_fund_hub import receive_orphan

        receive_orphan(record)
        messages.success(request, "Дело дети-сироты сохранено")
        return redirect("uzhv-orphans")

__all__ = [
    'UzhvYoungFamilyModalView',
    'UzhvOrphanModalView',
    'UzhvYoungFamiliesListView',
    'UzhvYoungFamilyEditView',
    'UzhvOrphansListView',
    'UzhvOrphanEditView',
]

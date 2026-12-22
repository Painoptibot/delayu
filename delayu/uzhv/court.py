"""Экраны АИС УЖВ: суды и исполнительные производства."""

from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import HousingCourtCaseForm, HousingEnforcementProceedingForm
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import HousingCourtCase, HousingEnforcementProceeding
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvCourtCaseModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        court_case = get_object_or_404(
            HousingCourtCase.objects.select_related("inspection", "prescription").prefetch_related(
                "enforcement_proceedings"
            ),
            pk=pk,
            subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_court_case_modal.html",
            {
                "court_case": court_case,
                "enforcements": list(court_case.enforcement_proceedings.order_by("-initiated_at")[:5]),
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvCourtCasesListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/court_cases_list.html"
    page_title = "Судебные дела"
    context_object_name = "court_cases"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingCourtCase.objects.filter(subsystem=sub).select_related(
            "inspection", "prescription"
        )
        status = self.request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(case_number__icontains=q)
                | Q(court_name__icontains=q)
                | Q(defendant_name__icontains=q)
            )
        building_id = (self.request.GET.get("building") or "").strip()
        if building_id.isdigit():
            qs = qs.filter(building_id=int(building_id))
        return qs.order_by("-next_hearing_date", "-case_number")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_choices"] = HousingCourtCase.Status.choices
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "court_cases"
        ctx["bulk_status_choices"] = HousingCourtCase.Status.choices
        return ctx

class UzhvCourtCaseCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/court_case_form.html"
    page_title = "Новое судебное дело"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        ctx["form"] = HousingCourtCaseForm(subsystem=sub)
        ctx["court_case"] = None
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingCourtCaseForm(request.POST, subsystem=sub)
        if form.is_valid():
            case = form.save(commit=False)
            case.subsystem = sub
            case.save()
            from delayu.services.uzhv_fund_hub import receive_court_case

            receive_court_case(case)
            messages.success(request, "Судебное дело зарегистрировано")
            return redirect("uzhv-court-cases")
        return self.render_to_response({**self.get_context_data(), "form": form})

class UzhvCourtCaseUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/court_case_form.html"
    page_title = "Судебное дело"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        court_case = get_object_or_404(HousingCourtCase, pk=self.kwargs["pk"], subsystem=sub)
        ctx["court_case"] = court_case
        ctx["page_title"] = court_case.case_number
        ctx["form"] = HousingCourtCaseForm(instance=court_case, subsystem=sub)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        court_case = get_object_or_404(HousingCourtCase, pk=pk, subsystem=sub)
        form = HousingCourtCaseForm(request.POST, instance=court_case, subsystem=sub)
        if form.is_valid():
            case = form.save()
            from delayu.services.uzhv_fund_hub import receive_court_case

            receive_court_case(case)
            messages.success(request, "Судебное дело сохранено")
            return redirect("uzhv-court-cases")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "court_case": court_case}
        )

class UzhvEnforcementProceedingsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/enforcement_list.html"
    page_title = "Исполнительные производства"
    context_object_name = "proceedings"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingEnforcementProceeding.objects.filter(subsystem=sub).select_related(
            "court_case"
        )
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(proceeding_number__icontains=q)
                | Q(debtor_name__icontains=q)
                | Q(court_case__case_number__icontains=q)
            )
        status = self.request.GET.get("status")
        if status in dict(HousingEnforcementProceeding.Status.choices):
            qs = qs.filter(status=status)
        return qs.order_by("-initiated_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["status_choices"] = HousingEnforcementProceeding.Status.choices
        return ctx

class UzhvEnforcementProceedingCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/enforcement_form.html"
    page_title = "Новое исполнительное производство"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        initial = {"initiated_at": timezone.now().date()}
        court_id = self.request.GET.get("court_case")
        if court_id and court_id.isdigit():
            cc = HousingCourtCase.objects.filter(pk=int(court_id), subsystem=sub).first()
            if cc:
                initial.update(
                    {
                        "court_case": cc.pk,
                        "debtor_name": cc.defendant_name,
                        "check_address": cc.check_address,
                        "proceeding_number": cc.ufssp_reference or "",
                    }
                )
        ctx["form"] = kwargs.get(
            "form", HousingEnforcementProceedingForm(initial=initial, subsystem=sub)
        )
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingEnforcementProceedingForm(request.POST, subsystem=sub)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.save()
            cc = obj.court_case
            if cc.ufssp_reference != obj.proceeding_number:
                cc.ufssp_reference = obj.proceeding_number
                if cc.status not in (
                    HousingCourtCase.Status.CLOSED,
                    HousingCourtCase.Status.CANCELLED,
                ):
                    cc.status = HousingCourtCase.Status.ENFORCEMENT
                cc.save(update_fields=["ufssp_reference", "status", "updated_at"])
            messages.success(request, "Исполнительное производство зарегистрировано")
            return redirect("uzhv-enforcement")
        return self.render_to_response(self.get_context_data(form=form))

class UzhvEnforcementProceedingUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/enforcement_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        proceeding = get_object_or_404(
            HousingEnforcementProceeding, pk=self.kwargs["pk"], subsystem=sub
        )
        ctx["proceeding"] = proceeding
        ctx["page_title"] = f"ИП {proceeding.proceeding_number}"
        ctx["form"] = HousingEnforcementProceedingForm(instance=proceeding, subsystem=sub)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        proceeding = get_object_or_404(HousingEnforcementProceeding, pk=pk, subsystem=sub)
        form = HousingEnforcementProceedingForm(request.POST, instance=proceeding, subsystem=sub)
        if form.is_valid():
            obj = form.save()
            if obj.status == HousingEnforcementProceeding.Status.COMPLETED and not obj.completed_at:
                obj.completed_at = timezone.now().date()
                obj.save(update_fields=["completed_at", "updated_at"])
            messages.success(request, "Сохранено")
            return redirect("uzhv-enforcement")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "proceeding": proceeding}
        )

__all__ = [
    'UzhvCourtCaseModalView',
    'UzhvCourtCasesListView',
    'UzhvCourtCaseCreateView',
    'UzhvCourtCaseUpdateView',
    'UzhvEnforcementProceedingsListView',
    'UzhvEnforcementProceedingCreateView',
    'UzhvEnforcementProceedingUpdateView',
]

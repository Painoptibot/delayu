"""Экраны АИС УЖВ: жилконтроль и предписания."""

from datetime import timedelta
from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import (
    HousingAdminProtocolForm,
    HousingInspectionForm,
    HousingInspectionOrderForm,
    HousingInspectionPlanForm,
    HousingPrescriptionForm,
)
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import (
    HousingInspection,
    HousingInspectionOrder,
    HousingInspectionPlan,
    HousingPrescription,
    MunicipalBuilding,
)
from delayu.services.uzhv_control import sync_overdue_prescriptions
from delayu.services.uzhv import (
    next_inspection_number,
    next_inspection_plan_number,
    next_inspection_order_number,
)
from delayu.services.uzhv_inspection_orders import (
    complete_inspection_order_for_inspection,
    spawn_inspection_from_order,
)
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvInspectionModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        inspection = get_object_or_404(
            HousingInspection.objects.select_related("building", "inspector"),
            pk=pk,
            subsystem=sub,
        )
        prescriptions = list(inspection.prescriptions.order_by("due_date")[:5])
        return render(
            request,
            "platform/uzhv/_inspection_modal.html",
            {
                "inspection": inspection,
                "prescriptions": prescriptions,
                "prescription_count": inspection.prescriptions.count(),
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvPrescriptionModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        prescription = get_object_or_404(
            HousingPrescription.objects.select_related("inspection", "inspection__building"),
            pk=pk,
            inspection__subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_prescription_modal.html",
            {
                "prescription": prescription,
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvInspectionsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/inspections_list.html"
    page_title = "Жилищный контроль"
    context_object_name = "inspections"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingInspection.objects.filter(subsystem=sub).select_related(
            "building", "inspector"
        )
        status = self.request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(inspection_number__icontains=q)
                | Q(check_subject__icontains=q)
                | Q(counterparty_name__icontains=q)
                | Q(building__address__icontains=q)
            )
        building_id = (self.request.GET.get("building") or "").strip()
        if building_id.isdigit():
            qs = qs.filter(building_id=int(building_id))
        return qs.order_by("-planned_date", "-inspection_number")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_choices"] = HousingInspection.Status.choices
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "inspections"
        ctx["bulk_status_choices"] = HousingInspection.Status.choices
        return ctx

class UzhvInspectionPlansListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/inspection_plans_list.html"
    page_title = "Планы внеплановых проверок"
    context_object_name = "plans"
    paginate_by = 20

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = (
            HousingInspectionPlan.objects.filter(subsystem=sub)
            .select_related("created_by")
            .annotate(inspection_count=Count("inspections"))
            .order_by("-period_from")
        )
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(plan_number__icontains=q) | Q(title__icontains=q))
        status = self.request.GET.get("status")
        if status in dict(HousingInspectionPlan.Status.choices):
            qs = qs.filter(status=status)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["status_choices"] = HousingInspectionPlan.Status.choices
        return ctx

class UzhvInspectionPlanCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_plan_form.html"
    page_title = "Новый план проверок"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        today = timezone.now().date()
        ctx["form"] = kwargs.get(
            "form",
            HousingInspectionPlanForm(
                initial={
                    "plan_number": next_inspection_plan_number(sub),
                    "period_from": today,
                    "period_to": today + timedelta(days=90),
                }
            ),
        )
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingInspectionPlanForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.created_by = request.user
            if obj.status == HousingInspectionPlan.Status.APPROVED and not obj.approved_at:
                obj.approved_at = timezone.now().date()
            obj.save()
            messages.success(request, f"План {obj.plan_number} создан")
            return redirect("uzhv-inspection-plan-detail", pk=obj.pk)
        return self.render_to_response(self.get_context_data(form=form))

class UzhvInspectionPlanDetailView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_plan_detail.html"
    page_title = "План проверок"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        plan = get_object_or_404(
            HousingInspectionPlan.objects.select_related("created_by"),
            pk=self.kwargs["pk"],
            subsystem=sub,
        )
        ctx["plan"] = plan
        ctx["page_title"] = plan.plan_number
        ctx["inspections"] = plan.inspections.select_related("building", "inspector").order_by(
            "-planned_date"
        )
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["can_create"] = _can(self.request.user, "create")
        return ctx

class UzhvInspectionPlanUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_plan_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        plan = get_object_or_404(HousingInspectionPlan, pk=self.kwargs["pk"], subsystem=sub)
        ctx["plan"] = plan
        ctx["page_title"] = f"План {plan.plan_number}"
        ctx["form"] = HousingInspectionPlanForm(instance=plan)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        plan = get_object_or_404(HousingInspectionPlan, pk=pk, subsystem=sub)
        form = HousingInspectionPlanForm(request.POST, instance=plan)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.status == HousingInspectionPlan.Status.APPROVED and not obj.approved_at:
                obj.approved_at = timezone.now().date()
            obj.save()
            messages.success(request, "План сохранён")
            return redirect("uzhv-inspection-plan-detail", pk=obj.pk)
        return self.render_to_response({**self.get_context_data(), "form": form, "plan": plan})

class UzhvInspectionOrdersListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/inspection_orders_list.html"
    page_title = "Предписания на проведение проверок"
    context_object_name = "orders"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingInspectionOrder.objects.filter(subsystem=sub).select_related(
            "building", "plan", "inspection"
        )
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(order_number__icontains=q)
                | Q(addressee__icontains=q)
                | Q(check_subject__icontains=q)
            )
        status = self.request.GET.get("status")
        if status in dict(HousingInspectionOrder.Status.choices):
            qs = qs.filter(status=status)
        if self.request.GET.get("overdue") == "1":
            today = timezone.now().date()
            qs = qs.exclude(
                status__in=[
                    HousingInspectionOrder.Status.COMPLETED,
                    HousingInspectionOrder.Status.CANCELLED,
                ]
            ).filter(conduct_by__lt=today)
        return qs.order_by("-issued_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["status_choices"] = HousingInspectionOrder.Status.choices
        ctx["filter_overdue"] = self.request.GET.get("overdue", "")
        return ctx

class UzhvInspectionOrderCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_order_form.html"
    page_title = "Новое предписание на проверку"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        initial = {
            "order_number": next_inspection_order_number(sub),
            "issued_at": timezone.now().date(),
            "conduct_by": timezone.now().date() + timedelta(days=14),
        }
        plan_id = self.request.GET.get("plan")
        if plan_id and plan_id.isdigit():
            plan = HousingInspectionPlan.objects.filter(pk=int(plan_id), subsystem=sub).first()
            if plan:
                initial["plan"] = plan.pk
        ctx["form"] = kwargs.get("form", HousingInspectionOrderForm(initial=initial, subsystem=sub))
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingInspectionOrderForm(request.POST, subsystem=sub)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.save()
            messages.success(request, f"Предписание {obj.order_number} зарегистрировано")
            return redirect("uzhv-inspection-orders")
        return self.render_to_response(self.get_context_data(form=form))

class UzhvInspectionOrderUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_order_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        order = get_object_or_404(HousingInspectionOrder, pk=self.kwargs["pk"], subsystem=sub)
        ctx["order"] = order
        ctx["page_title"] = order.order_number
        ctx["form"] = HousingInspectionOrderForm(instance=order, subsystem=sub)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        order = get_object_or_404(HousingInspectionOrder, pk=pk, subsystem=sub)
        action = request.POST.get("action", "save")
        if action == "spawn_inspection" and not order.inspection_id:
            inspection = spawn_inspection_from_order(order)
            messages.success(request, f"Создана проверка {inspection.inspection_number}")
            return redirect("uzhv-inspection-edit", pk=inspection.pk)
        form = HousingInspectionOrderForm(request.POST, instance=order, subsystem=sub)
        if form.is_valid():
            obj = form.save()
            if (
                obj.inspection_id
                and obj.inspection.status == HousingInspection.Status.COMPLETED
                and obj.status != HousingInspectionOrder.Status.COMPLETED
            ):
                obj.status = HousingInspectionOrder.Status.COMPLETED
                obj.save(update_fields=["status", "updated_at"])
            messages.success(request, "Сохранено")
            return redirect("uzhv-inspection-orders")
        return self.render_to_response({**self.get_context_data(), "form": form, "order": order})

class UzhvInspectionCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_form.html"
    page_title = "Новая проверка"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        initial = {"inspection_number": next_inspection_number(sub)}
        plan_id = self.request.GET.get("plan")
        if plan_id and plan_id.isdigit():
            plan = HousingInspectionPlan.objects.filter(pk=int(plan_id), subsystem=sub).first()
            if plan:
                initial["plan"] = plan.pk
                initial["inspection_type"] = HousingInspection.InspectionType.UNPLANNED
        building_id = self.request.GET.get("building")
        if building_id and building_id.isdigit():
            building = MunicipalBuilding.objects.filter(pk=int(building_id), subsystem=sub).first()
            if building:
                initial["building"] = building.pk
                initial["object_type"] = HousingInspection.ObjectType.MKD
        ctx["form"] = HousingInspectionForm(initial=initial, subsystem=sub)
        ctx["inspection"] = None
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingInspectionForm(request.POST, subsystem=sub)
        if form.is_valid():
            inspection = form.save(commit=False)
            inspection.subsystem = sub
            inspection.save()
            from delayu.services.uzhv_fund_hub import receive_inspection

            receive_inspection(inspection)
            messages.success(request, "Проверка зарегистрирована")
            return redirect("uzhv-inspection-edit", pk=inspection.pk)
        return self.render_to_response({**self.get_context_data(), "form": form})

class UzhvInspectionUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/inspection_form.html"
    page_title = "Проверка"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        inspection = get_object_or_404(
            HousingInspection.objects.select_related("building", "inspector"),
            pk=self.kwargs["pk"],
            subsystem=sub,
        )
        ctx["inspection"] = inspection
        ctx["page_title"] = inspection.inspection_number
        ctx["form"] = HousingInspectionForm(instance=inspection, subsystem=sub)
        ctx["prescriptions"] = inspection.prescriptions.all()
        ctx["prescription_form"] = HousingPrescriptionForm(
            initial={"issued_at": timezone.now().date()}
        )
        ctx["admin_protocols"] = inspection.admin_protocols.all()
        ctx["protocol_form"] = HousingAdminProtocolForm(
            initial={"protocol_date": timezone.now().date()}
        )
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        inspection = get_object_or_404(HousingInspection, pk=pk, subsystem=sub)
        if request.POST.get("form_type") == "prescription":
            pform = HousingPrescriptionForm(request.POST)
            if pform.is_valid():
                prescription = pform.save(commit=False)
                prescription.inspection = inspection
                prescription.save()
                if prescription.is_overdue:
                    prescription.status = HousingPrescription.Status.OVERDUE
                    prescription.save(update_fields=["status"])
                inspection.violations_found = True
                inspection.save(update_fields=["violations_found"])
                messages.success(request, "Предписание добавлено")
            else:
                messages.error(request, "Проверьте данные предписания")
            return redirect("uzhv-inspection-edit", pk=inspection.pk)
        if request.POST.get("form_type") == "protocol":
            pform = HousingAdminProtocolForm(request.POST)
            if pform.is_valid():
                protocol = pform.save(commit=False)
                protocol.inspection = inspection
                protocol.save()
                inspection.violations_found = True
                inspection.save(update_fields=["violations_found"])
                messages.success(request, "Протокол об АП добавлен")
            else:
                messages.error(request, "Проверьте данные протокола")
            return redirect("uzhv-inspection-edit", pk=inspection.pk)
        form = HousingInspectionForm(request.POST, instance=inspection, subsystem=sub)
        if form.is_valid():
            old_status = inspection.status
            obj = form.save()
            from delayu.services.uzhv_fund_hub import receive_inspection

            receive_inspection(obj)
            if (
                obj.status == HousingInspection.Status.COMPLETED
                and old_status != HousingInspection.Status.COMPLETED
            ):
                complete_inspection_order_for_inspection(obj)
            messages.success(request, "Проверка сохранена")
            return redirect("uzhv-inspections")
        ctx = self.get_context_data()
        ctx["form"] = form
        ctx["prescription_form"] = HousingPrescriptionForm(
            initial={"issued_at": timezone.now().date()}
        )
        ctx["protocol_form"] = HousingAdminProtocolForm(
            initial={"protocol_date": timezone.now().date()}
        )
        return self.render_to_response(ctx)

class UzhvPrescriptionsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/prescriptions_list.html"
    page_title = "Предписания об устранении"
    context_object_name = "prescriptions"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        sync_overdue_prescriptions(sub)
        from delayu.services.uzhv_overdue import (
            filter_prescriptions_assignee,
            parse_hub_assignee_filter,
        )

        assignee_id = parse_hub_assignee_filter(self.request.GET, self.request.user)
        qs = HousingPrescription.objects.filter(inspection__subsystem=sub).select_related(
            "inspection", "inspection__building", "inspection__inspector"
        )
        status = self.request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        if self.request.GET.get("overdue") == "1":
            today = timezone.now().date()
            qs = qs.exclude(
                status__in=[
                    HousingPrescription.Status.FULFILLED,
                    HousingPrescription.Status.CANCELLED,
                ]
            ).filter(due_date__lt=today)
        qs = filter_prescriptions_assignee(qs, assignee_id)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(prescription_number__icontains=q)
                | Q(description__icontains=q)
                | Q(inspection__inspection_number__icontains=q)
            )
        return qs.order_by("due_date", "prescription_number")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.services.uzhv_bulk import subsystem_assignees

        ctx["status_choices"] = HousingPrescription.Status.choices
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["filter_overdue"] = self.request.GET.get("overdue", "")
        ctx["filter_assignee"] = self.request.GET.get("assignee", "")
        ctx["assignee_users"] = subsystem_assignees(self.get_subsystem())
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "prescriptions"
        ctx["bulk_status_choices"] = HousingPrescription.Status.choices
        return ctx

class UzhvPrescriptionUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/prescription_form.html"
    page_title = "Предписание"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        prescription = get_object_or_404(
            HousingPrescription.objects.select_related("inspection", "inspection__building"),
            pk=self.kwargs["pk"],
            inspection__subsystem=sub,
        )
        ctx["prescription"] = prescription
        ctx["page_title"] = prescription.prescription_number
        ctx["form"] = HousingPrescriptionForm(instance=prescription)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        prescription = get_object_or_404(
            HousingPrescription, pk=pk, inspection__subsystem=sub
        )
        form = HousingPrescriptionForm(request.POST, instance=prescription)
        if form.is_valid():
            obj = form.save()
            if obj.status == HousingPrescription.Status.FULFILLED and not obj.fulfilled_at:
                obj.fulfilled_at = timezone.now().date()
                obj.save(update_fields=["fulfilled_at"])
            elif obj.is_overdue and obj.status not in (
                HousingPrescription.Status.FULFILLED,
                HousingPrescription.Status.CANCELLED,
            ):
                obj.status = HousingPrescription.Status.OVERDUE
                obj.save(update_fields=["status"])
            from delayu.services.uzhv_fund_hub import receive_prescription

            receive_prescription(obj)
            messages.success(request, "Предписание сохранено")
            return redirect("uzhv-prescriptions")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "prescription": prescription}
        )

__all__ = [
    'UzhvInspectionModalView',
    'UzhvPrescriptionModalView',
    'UzhvInspectionsListView',
    'UzhvInspectionPlansListView',
    'UzhvInspectionPlanCreateView',
    'UzhvInspectionPlanDetailView',
    'UzhvInspectionPlanUpdateView',
    'UzhvInspectionOrdersListView',
    'UzhvInspectionOrderCreateView',
    'UzhvInspectionOrderUpdateView',
    'UzhvInspectionCreateView',
    'UzhvInspectionUpdateView',
    'UzhvPrescriptionsListView',
    'UzhvPrescriptionUpdateView',
]

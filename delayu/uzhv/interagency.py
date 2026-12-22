"""Экраны АИС УЖВ: межведомственные запросы и протоколы."""

from datetime import timedelta
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import HousingAdminProtocolForm, HousingInteragencyRequestForm
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import HousingAdminProtocol, HousingInteragencyRequest
from delayu.services.uzhv_interagency import next_interagency_number, sync_overdue_interagency
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvInteragencyModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        interagency = get_object_or_404(
            HousingInteragencyRequest.objects.select_related("citizen", "housing_case"),
            pk=pk,
            subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_interagency_modal.html",
            {
                "interagency": interagency,
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvAdminProtocolModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        protocol = get_object_or_404(
            HousingAdminProtocol.objects.select_related("inspection", "inspection__building"),
            pk=pk,
            inspection__subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_admin_protocol_modal.html",
            {
                "protocol": protocol,
                "can_change": _can(request.user, "change"),
            },
        )

class UzhvInteragencyListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/interagency_list.html"
    page_title = "Межведомственные запросы"
    context_object_name = "requests"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        sync_overdue_interagency(sub)
        from delayu.services.uzhv_overdue import (
            filter_interagency_assignee,
            parse_hub_assignee_filter,
        )

        assignee_id = parse_hub_assignee_filter(self.request.GET, self.request.user)
        qs = HousingInteragencyRequest.objects.filter(subsystem=sub).select_related(
            "citizen", "housing_case", "housing_case__assignee", "created_by"
        )
        status = self.request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        if self.request.GET.get("overdue") == "1":
            today = timezone.now().date()
            qs = qs.exclude(
                status__in=[
                    HousingInteragencyRequest.Status.ANSWERED,
                    HousingInteragencyRequest.Status.CANCELLED,
                ]
            ).filter(due_date__lt=today)
        qs = filter_interagency_assignee(qs, assignee_id)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(request_number__icontains=q)
                | Q(recipient_name__icontains=q)
                | Q(subject__icontains=q)
            )
        return qs.order_by("-sent_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.services.uzhv_bulk import subsystem_assignees

        ctx["status_choices"] = HousingInteragencyRequest.Status.choices
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["filter_overdue"] = self.request.GET.get("overdue", "")
        ctx["filter_assignee"] = self.request.GET.get("assignee", "")
        ctx["assignee_users"] = subsystem_assignees(self.get_subsystem())
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "interagency"
        ctx["bulk_status_choices"] = HousingInteragencyRequest.Status.choices
        return ctx

class UzhvInteragencyCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/interagency_form.html"
    page_title = "Новый межвед. запрос"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        initial = {
            "request_number": next_interagency_number(sub),
            "channel": HousingInteragencyRequest.Channel.MANUAL,
            "due_date": timezone.now().date() + timedelta(days=30),
        }
        ctx["form"] = HousingInteragencyRequestForm(initial=initial, subsystem=sub)
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingInteragencyRequestForm(request.POST, subsystem=sub)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.created_by = request.user
            if obj.status == HousingInteragencyRequest.Status.ANSWERED and not obj.answered_at:
                obj.answered_at = timezone.now().date()
            obj.save()
            messages.success(request, "Запрос зарегистрирован")
            return redirect("uzhv-interagency")
        return self.render_to_response({**self.get_context_data(), "form": form})

class UzhvInteragencyUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/interagency_form.html"
    page_title = "Межведомственный запрос"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        obj = get_object_or_404(HousingInteragencyRequest, pk=self.kwargs["pk"], subsystem=sub)
        ctx["interagency"] = obj
        ctx["page_title"] = obj.request_number
        ctx["form"] = HousingInteragencyRequestForm(instance=obj, subsystem=sub)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        obj = get_object_or_404(HousingInteragencyRequest, pk=pk, subsystem=sub)
        form = HousingInteragencyRequestForm(request.POST, instance=obj, subsystem=sub)
        if form.is_valid():
            saved = form.save()
            from delayu.services.uzhv_fund_hub import receive_interagency

            receive_interagency(saved)
            if saved.status == HousingInteragencyRequest.Status.ANSWERED and not saved.answered_at:
                saved.answered_at = timezone.now().date()
                saved.save(update_fields=["answered_at"])
            messages.success(request, "Запрос сохранён")
            return redirect("uzhv-interagency")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "interagency": obj}
        )

class UzhvAdminProtocolsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/admin_protocols_list.html"
    page_title = "Протоколы об АП"
    context_object_name = "protocols"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingAdminProtocol.objects.filter(
            inspection__subsystem=sub
        ).select_related("inspection", "inspection__building")
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(protocol_number__icontains=q)
                | Q(violator_name__icontains=q)
                | Q(legal_article__icontains=q)
            )
        status = self.request.GET.get("status")
        if status in dict(HousingAdminProtocol.Status.choices):
            qs = qs.filter(status=status)
        return qs.order_by("-protocol_date")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "admin_protocols"
        ctx["bulk_status_choices"] = HousingAdminProtocol.Status.choices
        ctx["status_choices"] = HousingAdminProtocol.Status.choices
        ctx["filter_status"] = self.request.GET.get("status", "")
        return ctx

class UzhvAdminProtocolUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/admin_protocol_form.html"
    page_title = "Протокол об АП"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        protocol = get_object_or_404(
            HousingAdminProtocol.objects.select_related("inspection"),
            pk=self.kwargs["pk"],
            inspection__subsystem=sub,
        )
        ctx["protocol"] = protocol
        ctx["page_title"] = protocol.protocol_number
        ctx["form"] = HousingAdminProtocolForm(instance=protocol)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        protocol = get_object_or_404(
            HousingAdminProtocol, pk=pk, inspection__subsystem=sub
        )
        form = HousingAdminProtocolForm(request.POST, instance=protocol)
        if form.is_valid():
            form.save()
            messages.success(request, "Протокол сохранён")
            return redirect("uzhv-admin-protocols")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "protocol": protocol}
        )

__all__ = [
    'UzhvInteragencyModalView',
    'UzhvAdminProtocolModalView',
    'UzhvInteragencyListView',
    'UzhvInteragencyCreateView',
    'UzhvInteragencyUpdateView',
    'UzhvAdminProtocolsListView',
    'UzhvAdminProtocolUpdateView',
]

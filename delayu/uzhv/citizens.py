"""Экраны АИС УЖВ: граждане."""

from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import HousingCitizenForm
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import HousingCitizen
from delayu.services.access import user_can
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvCitizenUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/citizen_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        citizen = get_object_or_404(HousingCitizen, pk=self.kwargs["pk"], subsystem=sub)
        ctx["citizen"] = citizen
        ctx["page_title"] = citizen.full_name
        ctx["form"] = HousingCitizenForm(instance=citizen, subsystem=sub)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        citizen = get_object_or_404(HousingCitizen, pk=pk, subsystem=sub)
        form = HousingCitizenForm(request.POST, instance=citizen, subsystem=sub)
        if form.is_valid():
            form.save()
            messages.success(request, "Данные гражданина сохранены")
            return redirect("uzhv-citizens")
        return self.render_to_response({**self.get_context_data(), "form": form, "citizen": citizen})

CITIZEN_PAGE_SIZES = (10, 20, 50, 100, 150)


class UzhvCitizensListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/citizens_list.html"
    page_title = "Граждане"
    context_object_name = "citizens"
    paginate_by = 20

    def get_paginate_by(self, queryset):
        raw = (self.request.GET.get("per_page") or "").strip()
        try:
            size = int(raw)
        except (TypeError, ValueError):
            return self.paginate_by
        if size in CITIZEN_PAGE_SIZES:
            return size
        return self.paginate_by

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingCitizen.objects.filter(subsystem=sub).annotate(
            case_count=Count("cases")
        )
        q = self.request.GET.get("q", "").strip()
        if q:
            for token in q.split()[:4]:
                qs = qs.filter(
                    Q(last_name__icontains=token)
                    | Q(first_name__icontains=token)
                    | Q(middle_name__icontains=token)
                    | Q(snils__icontains=token)
                )
        if self.request.GET.get("has_cases") == "1":
            qs = qs.filter(case_count__gt=0)
        return qs.order_by("last_name", "first_name")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "citizens"
        ctx["bulk_status_choices"] = []
        ctx["filter_has_cases"] = self.request.GET.get("has_cases", "")
        ctx["page_size_options"] = CITIZEN_PAGE_SIZES
        ctx["page_size"] = self.get_paginate_by(self.object_list)
        from delayu.services.uzhv_map import buildings_for_citizens, map_block

        page = ctx.get("page_obj")
        visible = list(page.object_list if page is not None else self.object_list)
        houses = buildings_for_citizens(visible, self.get_subsystem())
        ctx.update(map_block(houses, geocode_limit=0))
        return ctx

class UzhvCitizenModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        citizen = get_object_or_404(HousingCitizen, pk=pk, subsystem=sub)
        cases = citizen.cases.all()[:10]
        contracts = citizen.contracts.select_related("premise").order_by("-signed_at")[:5]
        from delayu.services.uzhv_timeline import build_citizen_timeline
        from delayu.services.uzhv_map import citizen_map_block

        return render(
            request,
            "platform/uzhv/_citizen_modal.html",
            {
                "citizen": citizen,
                "cases": cases,
                "contracts": contracts,
                "can_change": _can(request.user, "change"),
                "can_create_case": _can(request.user, "create"),
                "can_create_appeal": user_can(request.user, "M24", "create"),
                "appeals_count": citizen.appeals.count(),
                "timeline": build_citizen_timeline(citizen, request=request),
                **citizen_map_block(citizen),
            },
        )

class UzhvCitizenCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/citizen_form.html"
    page_title = "Новый гражданин"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("form", HousingCitizenForm(subsystem=self.get_subsystem()))
        if "form" in kwargs:
            ctx["form"] = kwargs["form"]
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingCitizenForm(request.POST, subsystem=sub)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.save()
            messages.success(request, f"Гражданин {obj.full_name} добавлен")
            return redirect("uzhv-citizens")
        return self.render_to_response(self.get_context_data(form=form))

__all__ = [
    'UzhvCitizenUpdateView',
    'UzhvCitizensListView',
    'UzhvCitizenModalView',
    'UzhvCitizenCreateView',
]

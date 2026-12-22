"""Рабочий стол контура «АИС Имущество»."""

from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.views.generic import TemplateView

from delayu.mixins import PlatformLayoutMixin
from delayu.models_property import PropertyObject, PropertySubject
from delayu.property.base import PropertySubsystemMixin, visible_contour_codes
from delayu.services import property_analytics as pa
from delayu.services import property_dashboard as dashboard
from delayu.services import property_deadlines as pd
from delayu.services.property_roles import PROPERTY_MODULES, ROLE_SPECS

MODULE_URLS = {"P01": "property-registry", "P02": "property-subjects", "P03": "property-contracts", "P04": "property-methods",
               "P05": "property-payments", "P06": "property-debtors", "P07": "property-documents", "P08": "property-cabinet", "P09": "property-reports",
               "P10": "property-integrations", "P11": "property-migration", "P12": "property-print-templates",
               "P13": "property-decisions", "P14": "property-auctions", "P15": "property-control",
               "P16": "property-appeals", "P17": "property-tenant",
               "P18": "property-budget", "P19": "property-special", "P20": "property-families",
               "P21": "property-stock"}

MODULE_ICONS = {
    "P01": "ri-building-4-line",
    "P02": "ri-contacts-book-2-line",
    "P03": "ri-file-paper-2-line",
    "P04": "ri-calculator-line",
    "P05": "ri-bank-line",
    "P06": "ri-scales-3-line",
    "P07": "ri-file-text-line",
    "P08": "ri-user-shared-line",
    "P09": "ri-file-chart-line",
    "P10": "ri-exchange-box-line",
    "P11": "ri-database-2-line",
    "P12": "ri-settings-3-line",
    "P13": "ri-quill-pen-line",
    "P14": "ri-auction-line",
    "P15": "ri-shield-check-line",
    "P16": "ri-question-answer-line",
    "P17": "ri-store-2-line",
    "P18": "ri-book-2-line",
    "P19": "ri-archive-line",
    "P20": "ri-parent-line",
    "P21": "ri-stack-line",
}


class PropertyHubView(PropertySubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "property/hub.html"
    page_title = "Обзор АИС Имущество"
    module_code = ""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not visible_contour_codes(request.user):
            raise PermissionDenied("Нет доступа к модулям АИС Имущество")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        visible = set(visible_contour_codes(self.request.user))
        ctx["modules"] = [
            {
                "code": code,
                "name": name,
                "icon": MODULE_ICONS.get(code, "ri-apps-line"),
                "url": reverse(MODULE_URLS[code]) if code in MODULE_URLS else "",
            }
            for code, name, *_ in PROPERTY_MODULES
            if code in visible
        ]
        if "P01" in visible:
            subsystem = membership.subsystem
            active = PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
            ctx["stats"] = {
                "objects": active.count(),
                "real_estate": active.filter(subsection__startswith="1.").count(),
                "treasury": active.filter(in_treasury=True).count(),
                "subjects": PropertySubject.objects.filter(subsystem=subsystem, is_active=True).count(),
            }
        spec = ROLE_SPECS.get(membership.role.code) or {}
        ctx["role_label"] = spec.get("label") or membership.role.name
        subsystem = membership.subsystem
        mine = self.request.GET.get("mine") == "1"
        items = pd.collect(subsystem, modules=visible, assignee=self.request.user if mine else None)
        ctx.update(mine=mine, deadlines=items[:12], deadlines_total=len(items),
                   deadline_counts=[{"code": code, "label": label, "color": color, "count": count}
                                    for (code, (label, color)), count in zip(pd.LEVELS.items(), pd.counts(items).values(),
                                                                             strict=True)])
        if visible & {"P05", "P06"}:
            ctx["finance"] = dashboard.finance(subsystem)
        if "P01" in visible:
            income = pa.yield_analysis(subsystem)
            ctx["analytics"] = {
                "vacant": len(income["vacant"]), "vacant_lost": income["vacant_lost"],
                "below": len(income["below"]), "below_lost": income["below_lost"],
                "egrn": pa.egrn_summary(pa.egrn_state(subsystem)),
            }
        ctx["can_reports"] = "P09" in visible
        return ctx

"""Календарь контрольных сроков контура архитектуры. Тот же FullCalendar, что в ДелаЮ."""

import json

from django.views.generic import TemplateView

from delayu.irgig.base import ArchSubsystemMixin
from delayu.mixins import PlatformLayoutMixin
from delayu.services.irgig_work import control_calendar


class ArchCalendarView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/calendar.html"
    page_title = "Календарь сроков"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        mine = self.request.GET.get("mine") == "1"
        payload = control_calendar(membership.subsystem, membership.role.code, mine)
        ctx["events_json"] = json.dumps(payload["events"], ensure_ascii=False)
        ctx["kinds"] = payload["kinds"]
        ctx["burning"] = payload["burning"]
        ctx["filter_mine"] = mine
        ctx["page_title"] = "Календарь сроков"
        return ctx

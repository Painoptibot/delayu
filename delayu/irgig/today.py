"""Сегодня, неделя и поиск контура ИРГИГ."""

from django.views.generic import TemplateView

from delayu.irgig.base import ArchSubsystemMixin
from delayu.mixins import PlatformLayoutMixin
from delayu.services.irgig_work import auto_escalate, ensure_overdue_notices, search_contour, today_items, week_metrics


class ArchTodayView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/today.html"
    page_title = "Сегодня"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        auto_escalate(membership.subsystem)
        ensure_overdue_notices(membership.subsystem)
        role = membership.role.code
        ctx["items"] = today_items(membership.subsystem, role)
        ctx["role_label"] = membership.role.name
        ctx["for_dept"] = role == "arch_dept"
        ctx["empty_hint"] = (
            "Просрочек нет. Следующий шаг департамента — открыть дело, где договор ещё не подписан."
            if role == "arch_dept"
            else "Горящих шагов нет. Следующий шаг института — открыть дело и сдвинуть его по схеме."
        )
        return ctx


class ArchWeekView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/week.html"
    page_title = "Неделя руководителя"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["metrics"] = week_metrics(self.get_subsystem())
        return ctx


class ArchSearchView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/search.html"
    page_title = "Поиск"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        query = (self.request.GET.get("q") or "").strip()
        ctx["query"] = query
        ctx["found"] = search_contour(self.get_subsystem(), query)
        ctx["empty_hint"] = "Введите номер, муниципалитет или правообладателя — не короче двух букв."
        return ctx

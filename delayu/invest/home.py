"""Экраны инвестконтура: обзор, дашборд и сегодня."""

from io import BytesIO
from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.utils import timezone
from django.views.generic import TemplateView
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from delayu.forms_invest import InvestProjectForm
from delayu.mixins import ModulePermissionMixin
from delayu.models_invest import InvestExternalTask, InvestHandoff, InvestProject, InvestRoadmapItem
from delayu.services.access import user_can
from delayu.services.invest_dashboard import build_cockpit, build_dashboard
from delayu.services.invest_escalation import refresh_invest_sla
from delayu.services.invest_extracts import extracts_for_inbox
from delayu.services.invest_fgistp import fgistp_for_inbox
from delayu.services.invest_scope import projects_for_membership
from delayu.invest.base import (
    _role_home_for_membership,
    INVEST_ONBOARDING_STEPS,
    _invest_onboarding_state,
    InvestSubsystemMixin,
    _with_odysseus_cta,
    _passport_pdf_fonts,
)

class InvestHubView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/hub.html"
    page_title = "Обзор инвестконтура"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        projects = projects_for_membership(membership)
        ctx["stats"] = {
            "projects_total": projects.count(),
            "attraction": projects.filter(funnel=InvestProject.Funnel.ATTRACTION).count(),
            "support": projects.filter(funnel=InvestProject.Funnel.SUPPORT).count(),
        }
        ctx["recent_projects"] = projects.select_related("organization", "owner")[:8]
        ctx["can_create_project"] = user_can(self.request.user, self.module_code, "create")
        ctx["role_home"] = _role_home_for_membership(membership)
        return _with_odysseus_cta(self.request, ctx, membership=membership)

class InvestOnboardingView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/onboarding.html"
    page_title = "Онбординг инвестконтура"
    http_method_names = ["get", "post", "head", "options"]

    def post(self, request, *args, **kwargs):
        step_id = (request.POST.get("step_id") or "").strip()
        valid_ids = {step["id"] for step in INVEST_ONBOARDING_STEPS}
        if step_id in valid_ids:
            profile, state, invest = _invest_onboarding_state(request.user)
            completed = list(invest.get("completed") or [])
            if step_id not in completed:
                completed.append(step_id)
            invest["completed"] = completed
            state["invest"] = invest
            profile.onboarding_state = state
            profile.save(update_fields=["onboarding_state", "updated_at"])
            messages.success(request, "Шаг онбординга отмечен.")
        return redirect(reverse("invest-onboarding"))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        _, _, invest = _invest_onboarding_state(self.request.user)
        completed = set(invest.get("completed") or [])
        steps = []
        for index, step in enumerate(INVEST_ONBOARDING_STEPS, start=1):
            row = dict(step)
            row["index"] = index
            row["done"] = row["id"] in completed
            row["url"] = reverse(row["url_name"])
            steps.append(row)
        ctx["invest_onboarding_steps"] = steps
        ctx["invest_onboarding_completed"] = len(completed.intersection({step["id"] for step in steps}))
        ctx["invest_onboarding_total"] = len(steps)
        return ctx

class InvestDashboardView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    module_code = "I02"
    template_name = "invest/dashboard.html"
    page_title = "Дашборд руководителя"

    def get_dashboard_kwargs(self):
        return {
            "period": self.request.GET.get("period") or "",
            "date_from": parse_date(self.request.GET.get("from") or ""),
            "date_to": parse_date(self.request.GET.get("to") or ""),
        }

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["dashboard"] = build_dashboard(self.get_subsystem(), **self.get_dashboard_kwargs())
        ctx["period"] = self.request.GET.get("period") or "week"
        ctx["date_from"] = self.request.GET.get("from") or ""
        ctx["date_to"] = self.request.GET.get("to") or ""
        return ctx

class InvestDashboardExportView(InvestDashboardView):
    def get(self, request, *args, **kwargs):
        from openpyxl import Workbook
        from openpyxl.styles import Font

        dashboard = build_dashboard(self.get_subsystem(), **self.get_dashboard_kwargs())
        wb = Workbook()
        ws = wb.active
        ws.title = "Funnel"
        ws.append(["Воронка", "Стадия", "Проектов"])
        for funnel_name, counts in (
            ("Привлечение", dashboard["attraction_counts"]),
            ("Сопровождение", dashboard["support_counts"]),
        ):
            for stage, total in counts.items():
                ws.append([funnel_name, stage, total])

        overdue_ws = wb.create_sheet("Overdue")
        overdue_ws.append(["Показатель", "Значение"])
        overdue_ws.append(["Просрочено шагов", dashboard["overdue_count"]])
        overdue_ws.append(["Готовность пакетов, %", dashboard["packages_ready_pct"]])
        overdue_ws.append(["Активные брони", dashboard["active_bookings"]])

        bottlenecks_ws = wb.create_sheet("Bottlenecks")
        bottlenecks_ws.append(["МО", "Просрочено"])
        for row in dashboard["bottlenecks_by_org"]:
            bottlenecks_ws.append([row["organization_name"], row["overdue_count"]])

        industry_ws = wb.create_sheet("Industry")
        industry_ws.append(["Отрасль", "Проектов", "Инвестиции, млн руб.", "Рабочие места"])
        for row in dashboard["industry_metrics"]:
            industry_ws.append([row["industry"], row["projects"], row["investment_amount"], row["jobs"]])

        for sheet in wb.worksheets:
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            for column in sheet.columns:
                letter = column[0].column_letter
                sheet.column_dimensions[letter].width = max(len(str(cell.value or "")) for cell in column) + 2

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = 'attachment; filename="invest-dashboard.xlsx"'
        wb.save(response)
        return response

class InvestCockpitView(InvestDashboardView):
    template_name = "invest/cockpit.html"
    page_title = "Executive cockpit"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        cockpit = build_cockpit(self.get_subsystem(), **self.get_dashboard_kwargs())
        ctx["cockpit"] = cockpit
        ctx["dashboard"] = cockpit["dashboard"]
        return ctx

class InvestDashboardBriefView(InvestDashboardView):
    def get(self, request, *args, **kwargs):
        cockpit = build_cockpit(self.get_subsystem(), **self.get_dashboard_kwargs())
        buffer = BytesIO()
        pdf = canvas.Canvas(buffer, pagesize=A4, pageCompression=0)
        width, height = A4
        regular_font, bold_font = _passport_pdf_fonts()
        y = height - 48
        pdf.setFont(bold_font, 16)
        pdf.drawString(48, y, "Invest meeting brief")
        y -= 28
        pdf.setFont(regular_font, 10)
        rows = [
            ("Projects total", cockpit["kpis"]["projects_total"]),
            ("Attraction", cockpit["kpis"]["attraction"]),
            ("Support", cockpit["kpis"]["support"]),
            ("Overdue", cockpit["kpis"]["overdue"]),
            ("Packages ready pct", f"{cockpit['kpis']['packages_ready_pct']}%"),
            ("Active bookings", cockpit["kpis"]["active_bookings"]),
            ("SLA high", cockpit["sla_risk"]["high_count"]),
            ("SLA medium", cockpit["sla_risk"]["medium_count"]),
            (
                "Quarter target",
                f"{cockpit['quarter_target']['actual']} / {cockpit['quarter_target']['goal']}",
            ),
        ]
        for label, value in rows:
            pdf.setFont(bold_font, 10)
            pdf.drawString(48, y, f"{label}:")
            pdf.setFont(regular_font, 10)
            pdf.drawString(170, y, str(value))
            y -= 18

        y -= 10
        pdf.setFont(bold_font, 12)
        pdf.drawString(48, y, "Heat by MO")
        y -= 18
        pdf.setFont(regular_font, 10)
        for row in cockpit["heat_by_mo"][:8]:
            pdf.drawString(48, y, f"{row['organization_name']}: {row['overdue_count']}")
            y -= 16
        pdf.drawString(48, y, cockpit["heat_note"])
        pdf.showPage()
        pdf.save()
        response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="invest-meeting-brief.pdf"'
        return response

class InvestKanbanView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/kanban.html"
    page_title = "Канбан инвестпроектов"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        projects = projects_for_membership(self.get_membership()).select_related("organization", "owner")
        kanban = {}
        for funnel, _label in InvestProject.Funnel.choices:
            kanban[funnel] = {}
            for project in projects.filter(funnel=funnel).order_by("stage", "code"):
                column = kanban[funnel].setdefault(
                    project.stage,
                    {
                        "stage": project.stage,
                        "label": InvestProjectForm.STAGE_LABELS.get(project.stage, project.stage),
                        "projects": [],
                    },
                )
                column["projects"].append(project)
        ctx["kanban"] = kanban
        return ctx

class InvestInboxView(InvestSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "invest/inbox.html"
    page_title = "Сегодня"
    http_method_names = ["get", "post", "head", "options"]

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "refresh_sla":
            result = refresh_invest_sla(
                subsystem=self.get_subsystem(),
                user=request.user,
                request=request,
            )
            messages.success(
                request,
                f"SLA обновлены: дорожная карта {result['roadmap']}, задачи {result['external_tasks']}.",
            )
        return redirect(reverse("invest-inbox"))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        projects = projects_for_membership(membership)
        now = timezone.now()
        ctx["roadmap_items"] = (
            InvestRoadmapItem.objects.filter(project__in=projects)
            .filter(Q(status=InvestRoadmapItem.Status.OVERDUE) | Q(status=InvestRoadmapItem.Status.OPEN, due_at__lt=now))
            .select_related("project", "project__organization", "owner")
            .order_by("due_at", "code")[:50]
        )
        ctx["handoffs"] = (
            InvestHandoff.objects.filter(project__in=projects, status=InvestHandoff.Status.REQUESTED)
            .select_related("project", "project__organization", "requested_by")
            .order_by("created_at")[:50]
        )
        ctx["external_tasks"] = (
            InvestExternalTask.objects.filter(
                project__in=projects,
                status__in=(InvestExternalTask.Status.OPEN, InvestExternalTask.Status.OVERDUE),
            )
            .select_related("project", "organization")
            .order_by("due_at", "-created_at")[:50]
        )
        ctx["overdue_extracts"] = extracts_for_inbox(projects=projects, now=now)
        ctx["overdue_fgistp"] = fgistp_for_inbox(projects=projects, now=now)
        return ctx

__all__ = [
    'InvestHubView',
    'InvestOnboardingView',
    'InvestDashboardView',
    'InvestDashboardExportView',
    'InvestCockpitView',
    'InvestDashboardBriefView',
    'InvestKanbanView',
    'InvestInboxView',
]

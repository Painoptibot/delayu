"""Функциональные представления платформы (этапы 1–10)."""
import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView, DetailView, ListView, TemplateView, UpdateView, View

from delayu.forms import (
    DocumentUploadForm,
    MembershipForm,
    SubsystemForm,
)
from delayu.menu import get_active_membership
from delayu.mixins import ModulePermissionMixin, PlatformLayoutMixin
from delayu.models import (
    ActivityEvent,
    AuditLog,
    BPMTemplate,
    CaseFile,
    Correspondence,
    Department,
    DocumentFile,
    Favorite,
    ModuleCatalog,
    Organization,
    Role,
    RoleModulePermission,
    SavedFilter,
    Subsystem,
    SubsystemMembership,
    SubsystemModule,
    TaskItem,
    UserProfile,
)
from delayu.services import archive, audit, bpm
from delayu.services.access import get_membership_or_403, user_can

User = get_user_model()


def _ctx_membership(view):
    return get_membership_or_403(view.request)


from delayu.services.workplace import log_activity as _log_activity

# M01 — delayu.views_m01
# M07–M14 — delayu.views_workplace

# M22 — delayu.views_cases

class CaseArchiveView(ModulePermissionMixin, View):
    module_code = "M06"
    required_action = "archive"

    def post(self, request, pk):
        m = _ctx_membership(self)
        case = get_object_or_404(CaseFile, pk=pk, subsystem=m.subsystem)
        if case.is_archived:
            messages.warning(request, "Дело уже в архиве.")
            return redirect("platform-case-detail", pk=pk)
        reason = request.POST.get("archive_reason", "").strip()
        years_raw = request.POST.get("retention_years", "5").strip()
        try:
            retention_years = int(years_raw) if years_raw else 5
        except ValueError:
            retention_years = 5
        if retention_years < 0:
            retention_years = 0
        archive.archive_case(
            case,
            request.user,
            reason=reason,
            retention_years=retention_years if retention_years > 0 else None,
        )
        audit.log_action(
            request.user,
            m.subsystem,
            "archive.case",
            "CaseFile",
            case.pk,
            {"retention_years": retention_years},
            request,
        )
        messages.success(request, "Дело переведено в архив.")
        return redirect("platform-case-detail", pk=pk)


# M37–M41 — delayu.views_comms

# M33–M36 — delayu.views_bpm

# M23 — delayu.views_registries
# M24–M32 — delayu.views_correspondence

# M05 — delayu.views_documents

# M15–M21 — delayu.views_analytics

# M46 — delayu.views_audio
# M47–M66 — delayu.views_ai

# --- M02-M04 админ (M03 — delayu.views_users) ---
# M02 — delayu.views_roles; M04 — delayu.views_structure

# M42–M45 — delayu.views_integrations

# M73–M77 — delayu.views_operations

# M78–M82 — delayu.views_exploitation
# M83–M86 — delayu.views_ux

# --- M06 архив дел (список и операции — delayu.views_archive) ---

# --- Home enhanced ---
class AcceptanceView(LoginRequiredMixin, PlatformLayoutMixin, TemplateView):
    template_name = "platform/acceptance.html"


class HomeView(LoginRequiredMixin, PlatformLayoutMixin, TemplateView):
    template_name = "platform/home.html"

    def get(self, request, *args, **kwargs):
        from delayu.menu import _lookup_membership
        from delayu.services.uzhv_roles import department_home

        membership = _lookup_membership(request.user)
        if (
            membership
            and membership.subsystem.industry_template == "uzhv"
            and not request.user.is_superuser
            and getattr(membership.role, "code", "") != "uzhv_admin"
        ):
            return redirect(department_home(membership.role.code) or "uzhv-hub")
        if membership and membership.subsystem.industry_template == "arch":
            return redirect("arch-today")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Главная"
        m = get_active_membership(self.request.user)
        if not m:
            ctx["stats"] = {"cases": 0, "inbox": 0, "tasks": 0, "bpm_pending": 0, "documents": 0}
            ctx["kpi"] = {}
            ctx["module_breakdown"] = []
            ctx["queue_tabs"] = []
            ctx["weekly_summary"] = {"new_cases_week": 0, "overdue_cases": 0}
            ctx["dashboard_json"] = "{}"
            ctx["show_chart"] = False
            ctx["hide_breadcrumbs"] = True
            ctx["hide_corner_vote"] = True
            ctx["home_scope"] = "contour"
            ctx["home_title"] = "Входящие"
            ctx["department_rows"] = []
            ctx["overdue_cases"] = []
            ctx["activity_feed"] = []
            ctx["recent_cases"] = []
            ctx["quality"] = {}
            ctx["retention_alerts"] = []
            ctx["retention_expired_count"] = 0
            from delayu.welcome_scene import welcome_figure_for_role, welcome_scene_ready

            ctx["welcome_scene_ready"] = welcome_scene_ready()
            ctx["welcome_figure"] = welcome_figure_for_role("")
            return ctx
        from delayu.services.analytics import (
            home_queue_tabs,
            kpi_dashboard,
        )
        from delayu.services.home_screen import (
            activity_phrase,
            fold_activity,
            home_charts,
            home_date_label,
            home_doors,
            welcome_band,
        )

        sub = m.subsystem
        role = getattr(m.role, "code", "") or ""
        asked = self.request.GET.get("scope")
        if asked in ("mine", "contour"):
            scope = asked
        elif self.request.user.is_superuser or role == "admin" or role.endswith("_admin"):
            scope = "contour"
        else:
            scope = "mine"
        kpi = kpi_dashboard(sub)
        today = timezone.localdate()
        stats = {
            "cases": kpi.get("cases_total", 0),
            "inbox": kpi.get("corr_in_work", 0),
            "tasks": kpi.get("tasks_open", 0),
            "bpm_pending": kpi.get("bpm_pending", 0),
            "documents": 0,
        }
        queue_tabs = [
            tab
            for tab in home_queue_tabs(sub, user=self.request.user, mine=scope == "mine")
            if tab["rows"]
        ]
        ctx["kpi"] = kpi
        ctx["stats"] = stats
        ctx["queue_tabs"] = queue_tabs
        ctx["queue_has_rows"] = bool(queue_tabs)
        ctx["active_queue"] = 0
        ctx["home_date"] = home_date_label(today)
        first_name = (self.request.user.first_name or "").strip()
        ctx["home_greet"] = (
            first_name
            or (self.request.user.get_full_name() or "").strip()
            or self.request.user.get_username()
        )
        ctx["home_scope"] = scope
        ctx["home_title"] = queue_tabs[0]["label"] if queue_tabs else "Входящие"
        ctx["page_title"] = "Главная"
        doors = home_doors(sub, stats, "inbox")
        cards = [door for door in doors if door["count"]]
        if stats["inbox"] and not any(door["key"] == "inbox" for door in doors):
            cards.insert(
                0,
                {
                    "title": "Входящие",
                    "count": stats["inbox"],
                    "url_name": "platform-inbox",
                    "icon": "ri-mail-line",
                    "tone": "primary",
                },
            )
        ctx["home_doors"] = cards or doors[:1]
        ctx["hide_breadcrumbs"] = True
        ctx["hide_corner_vote"] = True
        charts = home_charts(sub, kpi, doors)
        ctx["home_charts"] = charts
        ctx["show_chart"] = bool(charts)
        ctx["dashboard_json"] = json.dumps(charts, ensure_ascii=False)
        overdue = CaseFile.objects.filter(
            subsystem=sub,
            is_archived=False,
            due_date__lt=today,
        ).exclude(status=CaseFile.Status.DONE)
        if scope == "mine":
            overdue = overdue.filter(assignee=self.request.user)
        ctx["overdue_cases"] = overdue.only("id", "number", "title", "due_date").order_by("due_date")[:8]
        activity = list(
            ActivityEvent.objects.filter(subsystem=sub)
            .exclude(verb="privacy_mode.toggle")
            .exclude(verb__startswith="privacy")
            .select_related("actor")
            .order_by("-created_at")[:8]
        )
        for event in activity:
            event.verb_label = activity_phrase(event.verb)
        ctx["activity_feed"] = fold_activity(activity)
        from delayu.services.exploitation import collect_health_metrics

        health = collect_health_metrics(sub)
        ctx["health_status"] = health.get("status")
        ctx["health_problems"] = health.get("problems") or ""
        ctx["welcome"] = welcome_band(self.request.user, m, scope, stats, health, self.request)
        from delayu.welcome_scene import welcome_figure_for_role, welcome_scene_ready

        ctx["welcome_scene_ready"] = welcome_scene_ready()
        ctx["welcome_figure"] = welcome_figure_for_role(getattr(m.role, "code", ""))
        return ctx


class HomeClaimView(LoginRequiredMixin, View):
    """Назначить входящее без исполнителя на текущего пользователя."""

    def post(self, request, pk):
        membership = get_membership_or_403(request)
        corr = get_object_or_404(
            Correspondence,
            pk=pk,
            subsystem=membership.subsystem,
            assignee__isnull=True,
        )
        corr.assignee = request.user
        if corr.status == Correspondence.Status.REGISTERED:
            corr.status = Correspondence.Status.IN_WORK
        corr.save(update_fields=["assignee", "status"])
        from delayu.services.events import record_event

        record_event(
            subsystem=membership.subsystem,
            actor=request.user,
            action="взял в работу",
            model_name="Correspondence",
            object_id=str(corr.pk),
            description=f"{corr.reg_number} — {(corr.subject or '')[:80]}",
            request=request,
        )
        scope = request.POST.get("scope")
        if scope not in ("mine", "contour"):
            scope = "contour"
        return redirect(f"{reverse('platform-home')}?scope={scope}")

"""Экраны АИС УЖВ: обзор, сроки и push."""

import json
from datetime import date, timedelta
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import (
    HousingAdminProtocol,
    HousingAppeal,
    HousingCitizen,
    HousingContract,
    HousingCourtCase,
    HousingInspection,
    HousingInteragencyRequest,
    HousingPrescription,
    HousingQueueCase,
    MunicipalBuilding,
    MunicipalPremise,
)
from delayu.services.access import user_can
from delayu.uzhv.base import UzhvSubsystemMixin, _can, User

class UzhvHubView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/hub.html"
    page_title = "Обзор АИС УЖВ"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        today = timezone.now().date()
        user = self.request.user
        from delayu.services.uzhv_bulk import subsystem_assignees
        from delayu.services.uzhv_overdue import (
            interagency_assignee_q,
            list_overdue_items,
            parse_hub_assignee_filter,
        )

        assignee_id = parse_hub_assignee_filter(self.request.GET, user)
        appeals_open = HousingAppeal.objects.filter(subsystem=sub).exclude(
            status__in=[HousingAppeal.Status.ANSWERED, HousingAppeal.Status.CLOSED]
        )
        from delayu.services.uzhv_map import map_center_for_points, map_points_for_uzhv

        map_points = map_points_for_uzhv(
            sub, include_geo_objects=user_can(user, "M67", "view")
        )
        map_center = map_center_for_points(map_points)
        ctx["map_points_json"] = json.dumps(map_points, ensure_ascii=False)
        ctx["map_center_json"] = json.dumps([map_center[0], map_center[1]])
        ctx["map_building_count"] = sum(1 for point in map_points if point.get("kind") == "building")
        ctx["stats"] = {
            "cases_active": HousingQueueCase.objects.filter(
                subsystem=sub,
                status__in=[
                    HousingQueueCase.Status.REGISTERED,
                    HousingQueueCase.Status.QUEUED,
                ],
            ).count(),
            "citizens": HousingCitizen.objects.filter(subsystem=sub).count(),
            "buildings": MunicipalBuilding.objects.filter(subsystem=sub).count(),
            "premises_free": MunicipalPremise.objects.filter(
                building__subsystem=sub, status=MunicipalPremise.Status.FREE
            ).count(),
            "contracts_active": HousingContract.objects.filter(
                subsystem=sub, is_active=True
            ).count(),
            "appeals_open": appeals_open.count(),
            "appeals_overdue": appeals_open.filter(due_date__lt=today).count(),
            "inspections_open": HousingInspection.objects.filter(
                subsystem=sub,
                status__in=[
                    HousingInspection.Status.PLANNED,
                    HousingInspection.Status.IN_PROGRESS,
                ],
            ).count(),
            "prescriptions_overdue": HousingPrescription.objects.filter(
                inspection__subsystem=sub,
                due_date__lt=today,
            )
            .exclude(
                status__in=[
                    HousingPrescription.Status.FULFILLED,
                    HousingPrescription.Status.CANCELLED,
                ]
            )
            .count(),
            "resettlement_buildings": MunicipalBuilding.objects.filter(
                subsystem=sub,
            )
            .filter(
                Q(in_resettlement_program=True)
                | Q(condition=MunicipalBuilding.Condition.EMERGENCY)
                | Q(condition=MunicipalBuilding.Condition.RENOVATION)
            )
            .count(),
            "court_cases_open": HousingCourtCase.objects.filter(
                subsystem=sub,
            )
            .exclude(
                status__in=[
                    HousingCourtCase.Status.CLOSED,
                    HousingCourtCase.Status.CANCELLED,
                ]
            )
            .count(),
            "interagency_awaiting": HousingInteragencyRequest.objects.filter(
                subsystem=sub,
                status__in=[
                    HousingInteragencyRequest.Status.SENT,
                    HousingInteragencyRequest.Status.AWAITING,
                    HousingInteragencyRequest.Status.OVERDUE,
                ],
            ).count(),
            "interagency_overdue": HousingInteragencyRequest.objects.filter(
                subsystem=sub,
                due_date__lt=today,
            )
            .exclude(
                status__in=[
                    HousingInteragencyRequest.Status.ANSWERED,
                    HousingInteragencyRequest.Status.CANCELLED,
                ]
            )
            .count(),
            "admin_protocols": HousingAdminProtocol.objects.filter(
                inspection__subsystem=sub
            ).count(),
        }
        ctx["recent_cases"] = (
            HousingQueueCase.objects.filter(subsystem=sub)
            .select_related("citizen", "assignee")
            .order_by("-updated_at")[:8]
        )
        urgent_qs = appeals_open.filter(
            due_date__lte=today + timedelta(days=5)
        ).select_related("citizen", "assignee")
        if assignee_id:
            urgent_qs = urgent_qs.filter(assignee_id=assignee_id)
        ctx["urgent_appeals"] = urgent_qs.order_by("due_date")[:5]
        pres_qs = (
            HousingPrescription.objects.filter(
                inspection__subsystem=sub,
                due_date__lt=today,
            )
            .exclude(
                status__in=[
                    HousingPrescription.Status.FULFILLED,
                    HousingPrescription.Status.CANCELLED,
                ]
            )
            .select_related("inspection", "inspection__building", "inspection__inspector")
            .order_by("due_date")
        )
        if assignee_id:
            pres_qs = pres_qs.filter(inspection__inspector_id=assignee_id)
        ctx["overdue_prescriptions"] = pres_qs[:5]
        if user.is_authenticated:
            ctx["my_cases"] = (
                HousingQueueCase.objects.filter(subsystem=sub, assignee=user)
                .exclude(
                    status__in=[
                        HousingQueueCase.Status.PROVIDED,
                        HousingQueueCase.Status.REMOVED,
                        HousingQueueCase.Status.REJECTED,
                    ]
                )
                .select_related("citizen")
                .order_by("-updated_at")[:5]
            )
            ctx["my_appeals"] = (
                appeals_open.filter(assignee=user)
                .select_related("citizen")
                .order_by("due_date")[:5]
            )
        else:
            ctx["my_cases"] = []
            ctx["my_appeals"] = []
        inter_qs = (
            HousingInteragencyRequest.objects.filter(
                subsystem=sub,
                due_date__lt=today,
            )
            .exclude(
                status__in=[
                    HousingInteragencyRequest.Status.ANSWERED,
                    HousingInteragencyRequest.Status.CANCELLED,
                ]
            )
            .select_related("citizen", "housing_case", "housing_case__assignee", "created_by")
            .order_by("due_date")
        )
        if assignee_id:
            inter_qs = inter_qs.filter(interagency_assignee_q(assignee_id))
        ctx["overdue_interagency"] = inter_qs[:5]
        ctx["overdue_items"] = list_overdue_items(sub, assignee_id=assignee_id, limit=20)
        ctx["hub_assignee_users"] = subsystem_assignees(sub)
        ctx["filter_assignee"] = self.request.GET.get("assignee", "")
        from delayu.services.uzhv_deadlines import upcoming_deadlines

        ctx["week_deadlines"] = upcoming_deadlines(sub, days=7, limit=12)
        if self.request.user.is_authenticated:
            from delayu.models import Notification
            from delayu.services.uzhv_notifications import (
                mark_uzhv_notifications_synced,
                should_sync_uzhv_notifications,
                sync_uzhv_deadline_notifications,
            )

            ctx["uzhv_unread_notifications"] = Notification.objects.filter(
                user=self.request.user,
                subsystem=sub,
                is_read=False,
            ).count()
            if should_sync_uzhv_notifications(self.request, sub):
                result = sync_uzhv_deadline_notifications(sub)
                mark_uzhv_notifications_synced(self.request, sub)
                n = result["created"]
                if n:
                    messages.info(
                        self.request,
                        f"Создано уведомлений по срокам: {n}. См. колокольчик в шапке.",
                    )
                    ctx["uzhv_unread_notifications"] = Notification.objects.filter(
                        user=self.request.user,
                        subsystem=sub,
                        is_read=False,
                    ).count()
        else:
            ctx["uzhv_unread_notifications"] = 0
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["show_create_hub"] = ctx["can_create"] or user_can(
            self.request.user, "M24", "create"
        )
        from delayu.services.uzhv_workload import build_assignee_workload

        ctx["workload_rows"] = build_assignee_workload(sub)[:10]
        from django.urls import reverse

        ctx["subsystem_code"] = sub.code
        ctx["public_appeal_path"] = reverse("uzhv-public-appeal", args=[sub.code])
        ctx["public_appeal_url"] = self.request.build_absolute_uri(ctx["public_appeal_path"])
        if self.request.GET.get("dismiss") == "push_banner":
            self.request.session["uzhv_push_banner_dismiss"] = True
            self.request.session.modified = True
        if self.request.user.is_authenticated:
            from delayu.services.uzhv_pwa import push_subscription_status, user_has_uzhv_membership

            push_status = push_subscription_status(self.request.user)
            ctx["uzhv_push_status"] = push_status
            ctx["show_uzhv_push_banner"] = (
                user_has_uzhv_membership(self.request.user)
                and not push_status["subscribed"]
                and not self.request.session.get("uzhv_push_banner_dismiss")
            )
        return ctx

class UzhvServiceWorkerView(View):
    """Service Worker для Web Push и уведомлений УЖВ."""

    def get(self, request):
        from django.conf import settings
        from django.http import HttpResponse

        path = settings.BASE_DIR / "src" / "assets" / "js" / "delayu-uzhv-sw.js"
        resp = HttpResponse(path.read_text(encoding="utf-8"), content_type="application/javascript")
        resp["Service-Worker-Allowed"] = "/"
        resp["Cache-Control"] = "no-cache"
        return resp

class UzhvMobileAlertsView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """JSON для PWA: просрочки и непрочитанные уведомления."""

    def get(self, request):
        from django.http import JsonResponse

        from delayu.services.uzhv_pwa import uzhv_user_alerts

        sub = self.get_subsystem()
        return JsonResponse(uzhv_user_alerts(sub, request.user))

class UzhvPushSubscribeView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Сохранение Web Push subscription пользователя."""

    def post(self, request):
        import json

        from django.http import JsonResponse

        from delayu.services.uzhv_pwa import save_push_subscription

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "invalid json"}, status=400)
        ok = save_push_subscription(request.user, payload)
        return JsonResponse({"ok": ok})

    def delete(self, request):
        from django.http import JsonResponse

        from delayu.services.uzhv_pwa import clear_push_subscription

        clear_push_subscription(request.user)
        return JsonResponse({"ok": True})

class UzhvPushTestView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Тестовое Web Push / локальное уведомление для текущего пользователя."""

    def post(self, request):
        from django.http import JsonResponse

        from delayu.services.uzhv_webpush import send_uzhv_web_push

        ok = send_uzhv_web_push(
            request.user,
            title="АИС УЖВ: тест",
            body="Push-канал работает. Просрочки будут приходить сюда.",
            url="/uzhv/",
        )
        return JsonResponse({"ok": ok, "push": ok})

class UzhvWorkloadExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    module_code = "U03"

    def get(self, request):
        from delayu.services.uzhv_workload import export_workload_xlsx

        return export_workload_xlsx(self.get_subsystem())

class UzhvAssigneeDashboardView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/assignee_dashboard.html"
    page_title = "Исполнитель"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        assignee = get_object_or_404(User, pk=kwargs["user_id"])
        from delayu.services.uzhv_bulk import subsystem_assignees
        from delayu.services.uzhv_overdue import list_overdue_items
        from delayu.services.uzhv_workload import assignee_workload_row

        allowed = {u.pk for u in subsystem_assignees(sub)}
        if assignee.pk not in allowed:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Исполнитель не в контуре подсистемы")
        row = assignee_workload_row(sub, assignee.pk)
        if not row:
            from django.http import Http404

            raise Http404()
        ctx["assignee"] = assignee
        ctx["workload"] = row
        ctx["overdue_items"] = list_overdue_items(sub, assignee_id=assignee.pk, limit=50)
        label = assignee.get_full_name() or assignee.username
        ctx["page_title"] = f"Исполнитель: {label}"
        return ctx

class UzhvDeadlinesCalendarView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/deadlines_calendar.html"
    page_title = "Календарь сроков"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        from delayu.services.uzhv_deadlines import (
            _week_start,
            deadlines_for_month,
            deadlines_grouped,
        )

        today = timezone.now().date()
        view_mode = self.request.GET.get("view", "week")
        if view_mode not in ("week", "month"):
            view_mode = "week"
        ctx["view_mode"] = view_mode
        ctx["today"] = today
        ctx["kind_legend"] = [
            ("appeal", "Обращения"),
            ("prescription", "Предписания"),
            ("interagency", "Межвед"),
            ("court", "Суд"),
        ]

        if view_mode == "month":
            raw_month = self.request.GET.get("month", "").strip()
            try:
                month_day = (
                    date.fromisoformat(raw_month + "-01")
                    if raw_month and len(raw_month) == 7
                    else today.replace(day=1)
                )
            except ValueError:
                month_day = today.replace(day=1)
            prev_m = (month_day.replace(day=1) - timedelta(days=1)).replace(day=1)
            if month_day.month == 12:
                next_m = month_day.replace(year=month_day.year + 1, month=1, day=1)
            else:
                next_m = month_day.replace(month=month_day.month + 1, day=1)
            ctx["month_value"] = month_day.strftime("%Y-%m")
            ctx["month_day"] = month_day
            ctx["prev_month"] = prev_m.strftime("%Y-%m")
            ctx["next_month"] = next_m.strftime("%Y-%m")
            ctx["events_json"] = json.dumps(
                deadlines_for_month(sub, month_day), ensure_ascii=False
            )
            return ctx

        raw = self.request.GET.get("start", "").strip()
        try:
            start = date.fromisoformat(raw) if raw else _week_start(today)
        except ValueError:
            start = _week_start(today)
        ctx["week_start"] = start
        ctx["week_end"] = start + timedelta(days=6)
        ctx["prev_week"] = (start - timedelta(days=7)).isoformat()
        ctx["next_week"] = (start + timedelta(days=7)).isoformat()
        ctx["deadline_groups"] = deadlines_grouped(sub, start=start, days=7)
        return ctx

class UzhvDeadlinesExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request):
        from delayu.services.uzhv_deadlines import export_deadlines_csv, export_deadlines_ical

        sub = self.get_subsystem()
        fmt = request.GET.get("format", "csv")
        try:
            days = min(90, max(7, int(request.GET.get("days", 30))))
        except ValueError:
            days = 30
        if fmt == "ical":
            return export_deadlines_ical(sub, days=days)
        return export_deadlines_csv(sub, days=days)

class UzhvOverdueExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request):
        from delayu.services.uzhv_overdue import (
            export_overdue_csv,
            export_overdue_xlsx,
            parse_hub_assignee_filter,
        )

        sub = self.get_subsystem()
        assignee_id = parse_hub_assignee_filter(request.GET, request.user)
        if request.GET.get("format") == "xlsx":
            return export_overdue_xlsx(sub, assignee_id=assignee_id)
        return export_overdue_csv(sub, assignee_id=assignee_id)

__all__ = [
    'UzhvHubView',
    'UzhvServiceWorkerView',
    'UzhvMobileAlertsView',
    'UzhvPushSubscribeView',
    'UzhvPushTestView',
    'UzhvWorkloadExportView',
    'UzhvAssigneeDashboardView',
    'UzhvDeadlinesCalendarView',
    'UzhvDeadlinesExportView',
    'UzhvOverdueExportView',
]

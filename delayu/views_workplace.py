"""M07–M14 — рабочее место: кабинет, задачи, календарь, канбан, Гант, уведомления, избранное, лента."""
import json
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, ListView, TemplateView, UpdateView

from delayu.forms import TaskItemForm
from delayu.forms_workplace import CabinetPrefsForm, CabinetProfileForm, FavoriteForm, SavedFilterForm
from delayu.mixins import ModulePermissionMixin, PlatformLayoutMixin
from delayu.models import (
    ActivityEvent,
    BPMTask,
    Favorite,
    Notification,
    SavedFilter,
    SubsystemMembership,
    TaskItem,
    UserProfile,
)
from delayu.models_business import CabinetProfileField, Correspondence
from delayu.services import studio
from delayu.services.access import user_can
from delayu.services.workplace import cabinet_stats, gantt_rows, log_activity, today_inbox_preview
from delayu.views_platform import _ctx_membership

User = get_user_model()


class CabinetView(ModulePermissionMixin, TemplateView):
    """Базовый контекст личного кабинета."""

    module_code = "M07"
    template_name = "platform/workplace/cabinet_account.html"
    cabinet_tab = "account"

    def post(self, request, *args, **kwargs):
        m = _ctx_membership(self)
        if not user_can(request.user, "M07", "change"):
            messages.error(request, "Нет прав на изменение профиля.")
            return redirect("platform-cabinet")
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        from delayu.services.cabinet_fields import ensure_cabinet_field_storage

        ensure_cabinet_field_storage()
        preset = (request.POST.get("avatar_preset") or "").strip()
        upload = request.FILES.get("avatar")
        if upload:
            from django.core.files.storage import default_storage
            from django.utils import timezone

            ext = upload.name.rsplit(".", 1)[-1].lower()[:8]
            if ext not in ("png", "jpg", "jpeg", "webp", "gif"):
                messages.error(request, "Допустимы изображения PNG, JPG или WebP.")
            else:
                prefs = dict(profile.theme_prefs or {})
                stamp = timezone.now().strftime("%Y%m%d%H%M%S")
                path = default_storage.save(
                    f"avatars/user_{request.user.pk}_{stamp}.{ext}", upload
                )
                old = prefs.get("avatar_media") or ""
                if old.startswith("avatars/") and old != path and default_storage.exists(old):
                    default_storage.delete(old)
                prefs["avatar_media"] = path
                prefs.pop("avatar_static", None)
                profile.theme_prefs = prefs
                profile.save(update_fields=["theme_prefs", "updated_at"])
                messages.success(request, "Фото профиля загружено.")
        elif preset.startswith("img/avatars/"):
            prefs = dict(profile.theme_prefs or {})
            prefs["avatar_static"] = preset
            prefs.pop("avatar_media", None)
            profile.theme_prefs = prefs
            profile.save(update_fields=["theme_prefs", "updated_at"])
            messages.success(request, "Аватар обновлён.")
        form = CabinetProfileForm(request.POST, subsystem=m.subsystem, profile=profile)
        if form.is_valid():
            form.save(request.user)
            log_activity(
                m.subsystem,
                request.user,
                "обновил профиль в личном кабинете",
                request.user,
                module_code="M07",
            )
            messages.success(request, "Данные профиля сохранены.")
            return redirect("platform-cabinet")
        messages.error(request, "Проверьте поля формы.")
        ctx = self.get_context_data()
        ctx["profile_form"] = form
        from delayu.services.cabinet_fields import profile_groups

        ctx["profile_field_groups"] = profile_groups(form, request.user, profile, m.subsystem)
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        u = self.request.user
        ctx["page_title"] = "Личный кабинет"
        ctx["stats"] = cabinet_stats(u, m.subsystem)
        ctx["tasks_open"] = TaskItem.objects.filter(
            subsystem=m.subsystem, assignee=u, completed_at__isnull=True
        ).order_by("-priority", "due_date")[:8]
        ctx["bpm_pending"] = BPMTask.objects.filter(
            assignee=u, status=BPMTask.Status.PENDING
        ).select_related("instance__case")[:5]
        ctx["notifications"] = Notification.objects.filter(
            user=u, subsystem=m.subsystem, is_read=False
        )[:8]
        ctx["favorites"] = Favorite.objects.filter(user=u).filter(
            Q(subsystem=m.subsystem) | Q(subsystem__isnull=True)
        )[:12]
        profile, _ = UserProfile.objects.get_or_create(user=u)
        ctx["profile"] = profile
        prefs = profile.theme_prefs or {}
        from delayu.services.user_avatar import avatar_url_for

        ctx["avatar_url"] = avatar_url_for(u)
        ctx["avatar_presets"] = [f"img/avatars/{i}.png" for i in range(1, 9)]
        ctx["avatar_preset_active"] = "" if prefs.get("avatar_media") else (prefs.get("avatar_static") or "")
        from delayu.services.cabinet_fields import (
            ensure_cabinet_field_storage,
            profile_groups,
            user_configures_cabinet,
        )

        ensure_cabinet_field_storage()
        ctx["profile_form"] = CabinetProfileForm(
            initial=CabinetProfileForm.initial_from_user(u, profile),
            subsystem=m.subsystem,
            profile=profile,
        )
        ctx["can_configure_fields"] = user_configures_cabinet(u, m)
        ctx["memberships"] = SubsystemMembership.objects.filter(user=u).select_related(
            "subsystem", "role", "organization"
        )
        mem = m
        ctx["active_membership"] = mem
        ctx["active_role"] = mem.role.name if mem else ""
        ctx["active_org"] = mem.organization.name if mem and mem.organization else ""
        ctx["can_change"] = user_can(u, "M07", "change")
        ctx["cabinet_tab"] = self.cabinet_tab
        ctx["cabinet_layout_json"] = json.dumps(
            studio.cabinet_widgets_for_profile(profile), ensure_ascii=False
        )
        ctx["inbox_preview"] = Correspondence.objects.filter(
            subsystem=m.subsystem,
            assignee=u,
            is_deleted=False,
        ).order_by("-reg_date")[:6]
        ctx["profile_field_groups"] = profile_groups(
            ctx["profile_form"], u, profile, m.subsystem
        )
        return ctx


class CabinetAccountView(CabinetView):
    template_name = "platform/workplace/cabinet_account.html"
    cabinet_tab = "account"


class _CabinetAdminMixin(LoginRequiredMixin, PlatformLayoutMixin):
    def dispatch(self, request, *args, **kwargs):
        from delayu.menu import get_active_membership
        from delayu.services.cabinet_fields import (
            ensure_cabinet_field_storage,
            seed_cabinet_fields,
            user_configures_cabinet,
        )

        if not request.user.is_authenticated:
            return self.handle_no_permission()
        ensure_cabinet_field_storage()
        membership = get_active_membership(request.user)
        if not user_configures_cabinet(request.user, membership):
            raise PermissionDenied("Настройку полей личного кабинета выполняет администратор контура.")
        seed_cabinet_fields(membership.subsystem)
        self.membership = membership
        return super().dispatch(request, *args, **kwargs)


class CabinetFieldsView(_CabinetAdminMixin, TemplateView):
    template_name = "platform/workplace/cabinet_fields.html"

    def get_context_data(self, **kwargs):
        from delayu.services.cabinet_fields import CabinetFieldConfigForm, cabinet_rows

        self.page_title = "Поля личного кабинета"
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = self.page_title
        from delayu.models import Subsystem
        from delayu.services.cabinet_fields import incomplete_cabinet_staff, removed_cabinet_fields, search_cabinet_staff

        ctx["fields"] = cabinet_rows(self.membership.subsystem)
        ctx["removed_fields"] = removed_cabinet_fields(self.membership.subsystem)
        ctx["other_subsystems"] = Subsystem.objects.exclude(pk=self.membership.subsystem_id).order_by("name")
        ctx["staff_query"] = (self.request.GET.get("staff") or "").strip()
        ctx["staff_hits"] = search_cabinet_staff(self.membership.subsystem, ctx["staff_query"])
        ctx["incomplete_staff"] = incomplete_cabinet_staff(self.membership.subsystem)
        ctx["create_form"] = CabinetFieldConfigForm(initial={"group_title": "Дополнительно", "sort_order": 500})
        return ctx

    def post(self, request, *args, **kwargs):
        from delayu.services.cabinet_fields import CabinetFieldConfigForm, cabinet_rows, next_field_code

        if request.POST.get("action") == "restore":
            from delayu.services.cabinet_fields import restore_cabinet_field

            row = get_object_or_404(
                CabinetProfileField,
                pk=request.POST.get("field_id"),
                subsystem=self.membership.subsystem,
                is_removed=True,
            )
            restore_cabinet_field(row)
            messages.success(request, f"Поле «{row.label}» снова в кабинете.")
            return redirect("platform-cabinet-fields")
        if request.POST.get("action") == "copy":
            from delayu.models import Subsystem
            from delayu.services.cabinet_fields import copy_cabinet_fields

            target = get_object_or_404(Subsystem, pk=request.POST.get("target"))
            copied = copy_cabinet_fields(self.membership.subsystem, target)
            messages.success(request, f"В контур «{target.name}» скопировано полей: {copied}.")
            return redirect("platform-cabinet-fields")
        if request.POST.get("action") == "create":
            form = CabinetFieldConfigForm(request.POST)
            if not form.is_valid():
                ctx = self.get_context_data()
                ctx["create_form"] = form
                messages.error(request, "Проверьте новое поле.")
                return self.render_to_response(ctx)
            data = form.cleaned_data
            CabinetProfileField.objects.create(
                subsystem=self.membership.subsystem,
                code=next_field_code(self.membership.subsystem, data["label"]),
                label=data["label"],
                group_title=data["group_title"] or "Дополнительно",
                field_type=data["field_type"],
                is_builtin=False,
                is_visible=bool(data["is_visible"]),
                is_required=bool(data["is_required"]),
                choices=data["choices"],
                sort_order=data["sort_order"],
            )
            messages.success(request, "Поле добавлено в личный кабинет.")
            return redirect("platform-cabinet-fields")
        visible = {int(pk) for pk in request.POST.getlist("visible") if pk.isdigit()}
        required = {int(pk) for pk in request.POST.getlist("required") if pk.isdigit()}
        for row in cabinet_rows(self.membership.subsystem):
            row.is_visible = row.pk in visible
            row.is_required = row.pk in required and row.is_visible
            row.save(update_fields=["is_visible", "is_required", "updated_at"])
        messages.success(request, "Показ и обязательность сохранены.")
        return redirect("platform-cabinet-fields")


class CabinetFieldEditView(_CabinetAdminMixin, TemplateView):
    template_name = "platform/workplace/cabinet_field_form.html"

    def _row(self):
        return get_object_or_404(
            CabinetProfileField, pk=self.kwargs["pk"], subsystem=self.membership.subsystem
        )

    def get_context_data(self, **kwargs):
        from delayu.services.cabinet_fields import CabinetFieldConfigForm

        row = self._row()
        self.page_title = f"Поле «{row.label}»"
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = self.page_title
        ctx["field_row"] = row
        ctx["form"] = kwargs.get("form") or CabinetFieldConfigForm(
            builtin=row.is_builtin,
            initial={
                "label": row.label,
                "group_title": row.group_title,
                "field_type": row.field_type,
                "is_visible": row.is_visible,
                "is_required": row.is_required,
                "choices": row.choices,
                "sort_order": row.sort_order,
            },
        )
        return ctx

    def post(self, request, *args, **kwargs):
        from delayu.services.cabinet_fields import CabinetFieldConfigForm

        row = self._row()
        form = CabinetFieldConfigForm(request.POST, builtin=row.is_builtin, initial={"field_type": row.field_type})
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        data = form.cleaned_data
        row.label = data["label"]
        row.group_title = data["group_title"] or ("Профиль" if row.is_builtin else "Дополнительно")
        if not row.is_builtin:
            row.field_type = data["field_type"]
            row.choices = data.get("choices") or ""
        row.is_visible = bool(data.get("is_visible"))
        row.is_required = bool(data.get("is_required")) and row.is_visible
        row.sort_order = data["sort_order"]
        row.save()
        messages.success(request, "Поле сохранено.")
        return redirect("platform-cabinet-fields")


class CabinetFieldDeleteView(_CabinetAdminMixin, View):
    def post(self, request, *args, **kwargs):
        row = get_object_or_404(
            CabinetProfileField, pk=kwargs["pk"], subsystem=self.membership.subsystem
        )
        label = row.label
        if row.is_builtin:
            row.is_removed = True
            row.is_visible = False
            row.is_required = False
            row.save(update_fields=["is_removed", "is_visible", "is_required", "updated_at"])
        else:
            row.delete()
        messages.success(request, f"Поле «{label}» удалено.")
        return redirect("platform-cabinet-fields")


class CabinetSecurityView(CabinetView):
    template_name = "platform/workplace/cabinet_security.html"
    cabinet_tab = "security"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.services.session_registry import list_user_sessions

        ctx["sessions"] = list_user_sessions(
            self.request.user, current_key=self.request.session.session_key or ""
        )
        return ctx


class CabinetSessionRevokeView(CabinetView):
    def post(self, request, *args, **kwargs):
        from delayu.services.session_registry import revoke_session

        if request.POST.get("others") == "1":
            from delayu.services.session_registry import list_user_sessions, revoke_session

            current = request.session.session_key or ""
            closed = 0
            for row in list_user_sessions(request.user, current_key=current):
                if row["is_active"] and not row["is_current"]:
                    if revoke_session(request.user, row["session_key"], current_key=current):
                        closed += 1
            messages.success(request, f"Завершено других сессий: {closed}.")
            return redirect("platform-cabinet-security")
        key = request.POST.get("session_key", "")
        if revoke_session(request.user, key, current_key=request.session.session_key or ""):
            messages.success(request, "Сессия завершена.")
        else:
            messages.error(request, "Не удалось завершить сессию.")
        return redirect("platform-cabinet-security")


class CabinetDelegationCreateView(CabinetView):
    def post(self, request, *args, **kwargs):
        from django.contrib.auth import get_user_model

        from delayu.services.delegation import create_delegation

        m = _ctx_membership(self)
        User = get_user_model()
        to_id = request.POST.get("to_user")
        start = request.POST.get("start_at")
        end = request.POST.get("end_at")
        try:
            to_user = User.objects.get(pk=to_id)
            from datetime import datetime

            start_at = datetime.strptime(start, "%Y-%m-%d").date()
            end_at = datetime.strptime(end, "%Y-%m-%d").date()
            create_delegation(
                subsystem=m.subsystem,
                from_user=request.user,
                to_user=to_user,
                start_at=start_at,
                end_at=end_at,
            )
            messages.success(request, f"Полномочия делегированы пользователю {to_user.username}.")
        except Exception as exc:
            messages.error(request, str(exc))
        return redirect("platform-cabinet-notifications")


class CabinetDelegationRevokeView(CabinetView):
    def post(self, request, *args, **kwargs):
        from delayu.models import Delegation
        from delayu.services.delegation import revoke_delegation

        m = _ctx_membership(self)
        deleg = get_object_or_404(
            Delegation, pk=request.POST.get("delegation_id"), subsystem=m.subsystem, from_user=request.user
        )
        revoke_delegation(deleg)
        messages.success(request, "Делегирование отозвано.")
        return redirect("platform-cabinet-notifications")


class CabinetBillingView(CabinetView):
    template_name = "platform/workplace/cabinet_billing.html"
    cabinet_tab = "billing"


class CabinetAccessView(CabinetView):
    template_name = "platform/workplace/cabinet_access.html"
    cabinet_tab = "access"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.models import ModuleCatalog, RoleModulePermission, SubsystemModule

        m = _ctx_membership(self)
        perms = []
        if m:
            enabled = SubsystemModule.objects.filter(
                subsystem=m.subsystem, enabled=True
            ).select_related("module")
            for link in enabled:
                mod = link.module
                rp = RoleModulePermission.objects.filter(role=m.role, module=mod).first()
                perms.append(
                    {
                        "code": mod.code,
                        "name": mod.name,
                        "view": bool(rp and rp.can_view),
                        "create": bool(rp and rp.can_create),
                        "change": bool(rp and rp.can_change),
                        "delete": bool(rp and rp.can_delete),
                    }
                )
        ctx["module_permissions"] = perms
        if m:
            from delayu.services.delegation import active_delegations_qs

            ctx["delegations_given"] = active_delegations_qs(
                subsystem=m.subsystem, user=self.request.user, direction="given"
            )
            ctx["delegations_received"] = active_delegations_qs(
                subsystem=m.subsystem, user=self.request.user, direction="received"
            )
            ctx["delegation_candidates"] = User.objects.filter(
                subsystem_memberships__subsystem=m.subsystem
            ).exclude(pk=self.request.user.pk).distinct().order_by("username")
        return ctx


class CabinetConnectionsView(CabinetView):
    template_name = "platform/workplace/cabinet_connections.html"
    cabinet_tab = "connections"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from django.conf import settings

        from delayu.services.uzhv_pwa import push_subscription_status, user_has_uzhv_membership

        u = self.request.user
        ctx["uzhv_user"] = user_has_uzhv_membership(u)
        if ctx["uzhv_user"]:
            ctx["uzhv_push_status"] = push_subscription_status(u)
            ctx["uzhv_vapid_public_key"] = getattr(settings, "UZHV_VAPID_PUBLIC_KEY", "")
            ctx["uzhv_push_subscribe_url"] = reverse("platform-cabinet-uzhv-push")
            ctx["uzhv_sw_url"] = reverse("uzhv-service-worker")
        return ctx


class CabinetUzhvPushView(ModulePermissionMixin, View):
    """Web Push subscribe/unsubscribe из личного кабинета (без активного контура УЖВ)."""

    module_code = "M07"

    def dispatch(self, request, *args, **kwargs):
        from delayu.services.uzhv_pwa import user_has_uzhv_membership

        if not user_has_uzhv_membership(request.user):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Нет доступа к контуру АИС УЖВ")
        return super().dispatch(request, *args, **kwargs)

    def post(self, request):
        import json

        from delayu.services.uzhv_pwa import save_push_subscription

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "invalid json"}, status=400)
        ok = save_push_subscription(request.user, payload)
        return JsonResponse({"ok": ok})

    def delete(self, request):
        from delayu.services.uzhv_pwa import clear_push_subscription

        clear_push_subscription(request.user)
        return JsonResponse({"ok": True})


class CabinetUzhvPushTestView(ModulePermissionMixin, View):
    module_code = "M07"

    def post(self, request):
        from delayu.services.uzhv_pwa import user_has_uzhv_membership
        from delayu.services.uzhv_webpush import send_uzhv_web_push

        if not user_has_uzhv_membership(request.user):
            return JsonResponse({"ok": False, "error": "no uzhv"}, status=403)
        ok = send_uzhv_web_push(
            request.user,
            title="АИС УЖВ: тест",
            body="Push-канал работает.",
            url="/uzhv/",
        )
        return JsonResponse({"ok": ok, "push": ok})


class CabinetPrefsView(ModulePermissionMixin, View):
    """Совместимость со старым URL — перенаправление в кабинет."""

    module_code = "M07"

    def post(self, request):
        return redirect("platform-cabinet")


class TodayView(ModulePermissionMixin, ListView):
    module_code = "M08"
    template_name = "platform/workplace/today.html"
    context_object_name = "tasks"
    paginate_by = 50

    def get_queryset(self):
        m = _ctx_membership(self)
        today = timezone.now().date()
        qs = TaskItem.objects.filter(
            subsystem=m.subsystem,
            assignee=self.request.user,
            completed_at__isnull=True,
        ).select_related("case")
        tab = self.request.GET.get("tab", "today")
        if tab == "overdue":
            qs = qs.filter(due_date__lt=today)
        elif tab == "week":
            qs = qs.filter(due_date__lte=today + timedelta(days=7))
        else:
            qs = qs.filter(Q(due_date=today) | Q(due_date__lt=today) | Q(due_date__isnull=True))
        return qs.order_by("due_date", "-priority")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Мне на сегодня"
        ctx["tab"] = self.request.GET.get("tab", "today")
        today = timezone.now().date()
        ctx["today"] = today
        tasks = list(ctx.get("tasks") or ctx.get("object_list") or [])
        ctx["overdue_count"] = sum(1 for t in tasks if t.due_date and t.due_date < today)
        ctx["high_priority_count"] = sum(1 for t in tasks if t.priority == 1)
        ctx["no_due_count"] = sum(1 for t in tasks if not t.due_date)
        ctx["can_create"] = user_can(self.request.user, "M08", "create")
        ctx["can_change"] = user_can(self.request.user, "M08", "change")
        m = _ctx_membership(self)
        profile, _ = UserProfile.objects.get_or_create(user=self.request.user)
        ctx["today_widgets"] = studio.today_widgets_for_profile(
            profile, subsystem=m.subsystem, role=m.role
        )
        ctx["today_widget_catalog"] = studio.TODAY_WIDGETS
        ctx["inbox_preview"] = today_inbox_preview(
            self.request.user, m.subsystem
        )
        return ctx


class TodayWidgetsSaveView(ModulePermissionMixin, View):
    """#46 — сохранение набора виджетов «Мне на сегодня»."""

    module_code = "M08"
    required_action = "change"

    def post(self, request):
        if request.content_type.startswith("application/json"):
            try:
                payload = json.loads(request.body.decode() or "{}")
            except json.JSONDecodeError:
                return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
            widget_ids = payload.get("widgets") or []
        else:
            widget_ids = request.POST.getlist("widgets")
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        widgets = studio.save_today_widgets(profile, widget_ids)
        if request.headers.get("Accept", "").startswith("application/json") or request.content_type.startswith(
            "application/json"
        ):
            return JsonResponse({"ok": True, "widgets": widgets})
        messages.success(request, "Настройки виджетов сохранены.")
        return redirect("platform-today")


class TaskFormModalView(ModulePermissionMixin, View):
    """Создание и редактирование задачи в модальном окне."""

    module_code = "M08"

    def _form_action(self, pk=None):
        if pk:
            return reverse("platform-task-form-modal-edit", kwargs={"pk": pk})
        return reverse("platform-task-form-modal")

    def get(self, request, pk=None):
        pk = pk or self.kwargs.get("pk")
        m = _ctx_membership(self)
        if pk:
            if not user_can(request.user, "M08", "change"):
                return JsonResponse({"error": "forbidden"}, status=403)
            task = get_object_or_404(TaskItem, pk=pk, subsystem=m.subsystem)
            form = TaskItemForm(instance=task, subsystem=m.subsystem)
            title = f"Задача: {task.title[:60]}"
        else:
            if not user_can(request.user, "M08", "create"):
                return JsonResponse({"error": "forbidden"}, status=403)
            form = TaskItemForm(subsystem=m.subsystem)
            title = "Новая задача"
        return render(
            request,
            "platform/workplace/_task_form_modal.html",
            {
                "form": form,
                "form_action": self._form_action(pk),
                "modal_title": title,
            },
        )

    def post(self, request, pk=None):
        pk = pk or self.kwargs.get("pk")
        m = _ctx_membership(self)
        if pk:
            if not user_can(request.user, "M08", "change"):
                return JsonResponse({"error": "forbidden"}, status=403)
            task = get_object_or_404(TaskItem, pk=pk, subsystem=m.subsystem)
            form = TaskItemForm(request.POST, instance=task, subsystem=m.subsystem)
        else:
            if not user_can(request.user, "M08", "create"):
                return JsonResponse({"error": "forbidden"}, status=403)
            form = TaskItemForm(request.POST, subsystem=m.subsystem)
            task = None
        if not form.is_valid():
            return render(
                request,
                "platform/workplace/_task_form_modal.html",
                {
                    "form": form,
                    "form_action": self._form_action(pk),
                    "modal_title": "Проверьте поля",
                },
                status=400,
            )
        obj = form.save(commit=False)
        obj.subsystem = m.subsystem
        if not pk:
            obj.assignee = obj.assignee or request.user
        obj.save()
        _remember_task_dates(obj)
        log_activity(
            m.subsystem,
            request.user,
            "обновил задачу" if pk else "создал задачу",
            obj.title,
            module_code="M08",
            link_path=reverse("platform-task-edit", kwargs={"pk": obj.pk}),
        )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": True})
        return redirect("platform-today")


class TaskModalView(ModulePermissionMixin, View):
    module_code = "M08"

    def get(self, request, pk):
        m = _ctx_membership(self)
        task = get_object_or_404(TaskItem, pk=pk, subsystem=m.subsystem)
        return render(
            request,
            "platform/workplace/_task_modal.html",
            {
                "task": task,
                "can_change": user_can(request.user, "M08", "change"),
            },
        )


class TaskCompleteView(ModulePermissionMixin, View):
    module_code = "M08"
    required_action = "change"

    def post(self, request, pk):
        m = _ctx_membership(self)
        task = get_object_or_404(
            TaskItem, pk=pk, subsystem=m.subsystem, assignee=request.user
        )
        task.completed_at = timezone.now()
        task.kanban_column = TaskItem.KanbanColumn.DONE
        task.save(update_fields=["completed_at", "kanban_column"])
        log_activity(
            m.subsystem,
            request.user,
            "завершил задачу",
            task.title,
            module_code="M08",
            link_path=reverse("platform-task-edit", kwargs={"pk": task.pk}),
        )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": True})
        messages.success(request, "Задача отмечена выполненной.")
        return redirect("platform-today")


class TaskCreateView(ModulePermissionMixin, CreateView):
    module_code = "M08"
    required_action = "create"
    model = TaskItem
    form_class = TaskItemForm
    template_name = "platform/workplace/task_form.html"
    success_url = reverse_lazy("platform-today")

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        kw["subsystem"] = _ctx_membership(self).subsystem
        return kw

    def get_success_url(self):
        nxt = self.request.POST.get("next") or self.request.GET.get("next")
        if nxt == "kanban":
            return reverse("platform-kanban")
        if nxt == "gantt":
            return reverse("platform-gantt")
        return reverse("platform-today")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Новая задача"
        ctx["next_target"] = self.request.GET.get("next") or self.request.POST.get("next") or ""
        return ctx

    def form_valid(self, form):
        m = _ctx_membership(self)
        form.instance.subsystem = m.subsystem
        form.instance.assignee = form.instance.assignee or self.request.user
        resp = super().form_valid(form)
        log_activity(
            m.subsystem,
            self.request.user,
            "создал задачу",
            form.instance.title,
            module_code="M08",
            link_path=reverse("platform-task-edit", kwargs={"pk": form.instance.pk}),
        )
        return resp


class TaskUpdateView(ModulePermissionMixin, UpdateView):
    module_code = "M08"
    required_action = "change"
    model = TaskItem
    form_class = TaskItemForm
    template_name = "platform/workplace/task_form.html"
    success_url = reverse_lazy("platform-today")

    def get_queryset(self):
        return TaskItem.objects.filter(subsystem=_ctx_membership(self).subsystem)

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        kw["subsystem"] = _ctx_membership(self).subsystem
        return kw

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Задача"
        return ctx

    def form_valid(self, form):
        response = super().form_valid(form)
        _remember_task_dates(form.instance)
        return response


class CalendarView(ModulePermissionMixin, TemplateView):
    module_code = "M09"
    template_name = "platform/workplace/calendar.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Календарь"
        mine = self.request.GET.get("mine") == "1"
        qs = TaskItem.objects.filter(subsystem=m.subsystem).exclude(
            completed_at__isnull=False
        )
        if mine:
            qs = qs.filter(assignee=self.request.user)
        events = []
        for t in qs.select_related("case")[:300]:
            start = t.start_date or t.due_date
            if not start:
                continue
            end = t.gantt_end_date
            if not t.due_date and not t.start_date:
                label, bg, fg = "holiday", "#28c76f", "#ffffff"
            elif t.priority == 1:
                label, bg, fg = "personal", "#ff4c51", "#ffffff"
            elif t.priority == 2:
                label, bg, fg = "family", "#ff9f43", "#ffffff"
            else:
                label, bg, fg = "business", "#7367f0", "#ffffff"
            events.append(
                {
                    "id": str(t.pk),
                    "title": t.title,
                    "start": start.isoformat(),
                    "end": (end.isoformat() if end and end != start else None),
                    "url": reverse("platform-task-edit", kwargs={"pk": t.pk}),
                    "allDay": True,
                    "backgroundColor": bg,
                    "borderColor": bg,
                    "textColor": fg,
                    "classNames": [f"fc-event-{label}"],
                    "extendedProps": {
                        "calendar": label,
                        "case": t.case.number if t.case else "",
                        "priority": t.priority,
                    },
                }
            )
        ctx["events_json"] = json.dumps(events, ensure_ascii=False)
        ctx["filter_mine"] = mine
        return ctx


class KanbanView(ModulePermissionMixin, TemplateView):
    module_code = "M10"
    template_name = "platform/workplace/kanban.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Канбан"
        mine = self.request.GET.get("mine") == "1"
        qs = TaskItem.objects.filter(subsystem=m.subsystem, completed_at__isnull=True)
        if mine:
            qs = qs.filter(assignee=self.request.user)
        ctx["filter_mine"] = mine
        ctx["column_data"] = [
            {
                "code": col[0],
                "label": col[1],
                "tasks": qs.filter(kanban_column=col[0]).select_related("assignee", "case").prefetch_related("references", "attachments")[:50],
            }
            for col in TaskItem.KanbanColumn.choices
        ]
        ctx["can_change"] = user_can(self.request.user, "M10", "change") or user_can(
            self.request.user, "M08", "change"
        )
        ctx["can_create"] = user_can(self.request.user, "M08", "create")
        return ctx


class KanbanMoveView(ModulePermissionMixin, View):
    module_code = "M10"
    required_action = "view"

    def post(self, request, pk):
        m = _ctx_membership(self)
        if not (
            user_can(request.user, "M10", "change") or user_can(request.user, "M08", "change")
        ):
            messages.error(request, "Недостаточно прав, чтобы перенести задачу.")
            return redirect("platform-kanban")
        task = get_object_or_404(TaskItem, pk=pk, subsystem=m.subsystem)
        col = request.POST.get("column")
        if col in dict(TaskItem.KanbanColumn.choices):
            task.kanban_column = col
            if col == TaskItem.KanbanColumn.DONE:
                task.completed_at = timezone.now()
            else:
                task.completed_at = None
            task.save(update_fields=["kanban_column", "completed_at"])
            log_activity(
                m.subsystem,
                request.user,
                f"перенёс задачу в «{dict(TaskItem.KanbanColumn.choices)[col]}»",
                task.title,
                module_code="M10",
            )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": True, "column": col})
        return redirect("platform-kanban")


def _parse_posted_date(raw):
    from datetime import datetime

    text = (raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return False


def _remember_task_dates(task):
    """Срок, сохранённый в Ганте, остаётся и на связанном блоке карты."""
    from delayu.models import MindBinding

    binding = (
        MindBinding.objects.filter(task=task, kind=MindBinding.Kind.TASK)
        .select_related("node")
        .first()
    )
    if not binding:
        return
    node = binding.node
    node.start_on = task.start_date
    node.due_on = task.due_date
    node.save(update_fields=["start_on", "due_on"])


class GanttUpdateView(ModulePermissionMixin, View):
    module_code = "M11"
    required_action = "view"

    def post(self, request, pk):
        m = _ctx_membership(self)
        if not (
            user_can(request.user, "M11", "change") or user_can(request.user, "M08", "change")
        ):
            messages.error(request, "Недостаточно прав, чтобы менять срок.")
            return redirect("platform-gantt")
        task = get_object_or_404(TaskItem, pk=pk, subsystem=m.subsystem)
        start = _parse_posted_date(request.POST.get("start_date"))
        due = _parse_posted_date(request.POST.get("due_date"))
        if start is False or due is False:
            messages.error(request, "Дата указана неверно.")
            return redirect("platform-gantt")
        raw_days = (request.POST.get("duration_days") or "").strip()
        days = int(raw_days) if raw_days.isdigit() else None
        if start and due and due < start:
            messages.error(request, "Окончание не может быть раньше начала.")
            return redirect("platform-gantt")
        if start and due:
            task.start_date = start
            task.due_date = due
            task.duration_days = (due - start).days + 1
        elif start:
            span = max(1, days or task.duration_days or 1)
            task.start_date = start
            task.duration_days = span
            task.due_date = start + timedelta(days=span - 1)
        elif due:
            task.due_date = due
            if task.start_date is None:
                task.start_date = due
            if task.due_date < task.start_date:
                task.start_date = due
            task.duration_days = (task.due_date - task.start_date).days + 1
        elif days:
            task.duration_days = max(1, days)
            if task.start_date:
                task.due_date = task.start_date + timedelta(days=task.duration_days - 1)
        task.save()
        _remember_task_dates(task)
        messages.success(request, "Срок задачи сохранён.")
        return redirect("platform-gantt")


class GanttView(ModulePermissionMixin, TemplateView):
    module_code = "M11"
    template_name = "platform/workplace/gantt.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Планировщик (Гант)"
        mine = self.request.GET.get("mine") == "1"
        user = self.request.user if mine else None
        ctx["rows"] = gantt_rows(m.subsystem, user=user)
        ctx["filter_mine"] = mine
        ctx["can_change"] = user_can(self.request.user, "M11", "change") or user_can(
            self.request.user, "M08", "change"
        )
        ctx["can_create"] = user_can(self.request.user, "M08", "create")
        pending = TaskItem.objects.filter(
            subsystem=m.subsystem, completed_at__isnull=True, start_date__isnull=True, due_date__isnull=True
        )
        if user:
            pending = pending.filter(assignee=user)
        ctx["undated"] = pending.select_related("assignee").prefetch_related("references", "attachments")[:50]
        return ctx


class NotificationsView(ModulePermissionMixin, ListView):
    module_code = "M12"
    template_name = "platform/workplace/notifications.html"
    context_object_name = "notifications"
    paginate_by = 30

    def get_queryset(self):
        m = _ctx_membership(self)
        qs = Notification.objects.filter(user=self.request.user, subsystem=m.subsystem)
        level = self.request.GET.get("level")
        if level:
            qs = qs.filter(level=level)
        unread = self.request.GET.get("unread")
        if unread == "1":
            qs = qs.filter(is_read=False)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Уведомления"
        ctx["filter_level"] = self.request.GET.get("level", "")
        ctx["filter_unread"] = self.request.GET.get("unread", "")
        ctx["levels"] = Notification.Level.choices
        ctx["can_change"] = user_can(self.request.user, "M12", "change")
        return ctx


class NotificationReadView(ModulePermissionMixin, View):
    module_code = "M12"
    required_action = "change"

    def post(self, request, pk):
        m = _ctx_membership(self)
        n = get_object_or_404(Notification, pk=pk, user=request.user, subsystem=m.subsystem)
        n.is_read = True
        n.save(update_fields=["is_read"])
        if n.link:
            return redirect(n.link)
        return redirect("platform-notifications")


class NotificationReadAllView(ModulePermissionMixin, View):
    module_code = "M12"
    required_action = "change"

    def post(self, request):
        m = _ctx_membership(self)
        Notification.objects.filter(
            user=request.user, subsystem=m.subsystem, is_read=False
        ).update(is_read=True)
        messages.success(request, "Все уведомления прочитаны.")
        return redirect("platform-notifications")


class FavoritesView(ModulePermissionMixin, TemplateView):
    module_code = "M13"
    template_name = "platform/workplace/favorites.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        u = self.request.user
        ctx["page_title"] = "Избранное и фильтры"
        ctx["favorites"] = Favorite.objects.filter(user=u).filter(
            Q(subsystem=m.subsystem) | Q(subsystem__isnull=True)
        )
        ctx["saved_filters"] = SavedFilter.objects.filter(
            user=u
        ).filter(Q(subsystem=m.subsystem) | Q(subsystem__isnull=True))
        ctx["favorite_form"] = FavoriteForm()
        ctx["filter_form"] = SavedFilterForm()
        ctx["can_create"] = user_can(u, "M13", "create")
        ctx["can_delete"] = user_can(u, "M13", "delete")
        return ctx

    def post(self, request, *args, **kwargs):
        m = _ctx_membership(self)
        action = request.POST.get("action")
        if action == "favorite" and user_can(request.user, "M13", "create"):
            form = FavoriteForm(request.POST)
            if form.is_valid():
                fav = form.save(commit=False)
                fav.user = request.user
                fav.subsystem = m.subsystem
                fav.save()
                messages.success(request, "Закладка добавлена.")
            else:
                messages.error(request, "Не удалось сохранить закладку.")
        elif action == "filter" and user_can(request.user, "M13", "create"):
            form = SavedFilterForm(request.POST)
            if form.is_valid():
                import json as _json

                try:
                    params = _json.loads(form.cleaned_data["params_json"] or "{}")
                except _json.JSONDecodeError:
                    messages.error(request, "Некорректный JSON параметров.")
                    return redirect("platform-favorites")
                SavedFilter.objects.create(
                    user=request.user,
                    subsystem=m.subsystem,
                    module_code=form.cleaned_data["module_code"],
                    name=form.cleaned_data["name"],
                    params=params,
                )
                messages.success(request, "Фильтр сохранён.")
            else:
                messages.error(request, "Проверьте форму фильтра.")
        return redirect("platform-favorites")


class FavoriteDeleteView(ModulePermissionMixin, View):
    module_code = "M13"
    required_action = "delete"

    def post(self, request, pk):
        m = _ctx_membership(self)
        from django.http import Http404

        fav = get_object_or_404(Favorite, pk=pk, user=request.user)
        if fav.subsystem_id and fav.subsystem_id != m.subsystem_id:
            raise Http404("Закладка другого контура")
        fav.delete()
        messages.success(request, "Закладка удалена.")
        return redirect("platform-favorites")


class SavedFilterDeleteView(ModulePermissionMixin, View):
    module_code = "M13"
    required_action = "delete"

    def post(self, request, pk):
        m = _ctx_membership(self)
        sf = get_object_or_404(SavedFilter, pk=pk, user=request.user)
        if sf.subsystem_id and sf.subsystem_id != m.subsystem_id:
            return redirect("platform-favorites")
        sf.delete()
        messages.success(request, "Фильтр удалён.")
        return redirect("platform-favorites")


class ActivityView(ModulePermissionMixin, ListView):
    module_code = "M14"
    template_name = "platform/workplace/activity.html"
    context_object_name = "events"
    paginate_by = 50

    def get_queryset(self):
        m = _ctx_membership(self)
        qs = ActivityEvent.objects.filter(subsystem=m.subsystem).select_related("actor")
        module = self.request.GET.get("module", "").strip()
        if module:
            qs = qs.filter(module_code=module)
        mine = self.request.GET.get("mine") == "1"
        if mine:
            qs = qs.filter(actor=self.request.user)
        q = self.request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(Q(target_repr__icontains=q) | Q(verb__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Лента активности"
        ctx["filter_module"] = self.request.GET.get("module", "")
        ctx["filter_mine"] = self.request.GET.get("mine") == "1"
        ctx["search_q"] = self.request.GET.get("q", "")
        base_qs = ActivityEvent.objects.filter(subsystem=m.subsystem)
        today = timezone.now().date()
        ctx["stats"] = {
            "total": base_qs.count(),
            "today": base_qs.filter(created_at__date=today).count(),
            "mine": base_qs.filter(actor=self.request.user).count(),
        }
        from django.db.models import Count

        ctx["module_stats"] = list(
            base_qs.exclude(module_code="")
            .values("module_code")
            .annotate(cnt=Count("id"))
            .order_by("-cnt")[:8]
        )
        return ctx

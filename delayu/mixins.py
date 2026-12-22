from django.contrib.auth.mixins import LoginRequiredMixin

from delayu.menu import build_menu_for_membership, get_active_membership
from delayu.services.access import user_can
from web_project import TemplateLayout


class PlatformLayoutMixin:
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        membership = get_active_membership(self.request.user)
        context["active_membership"] = membership
        context["can"] = lambda code, act="view": user_can(self.request.user, code, act)
        from delayu.services.privacy import user_may_view_pii

        context["allow_pii"] = user_may_view_pii(self.request.user, self.request)
        from delayu.services.demo_mode import is_demo_mode

        context["demo_mode"] = is_demo_mode(self.request)
        membership = context.get("active_membership") or get_active_membership(self.request.user)
        if membership:
            from delayu.services.ai import is_ai_enabled

            context["ai_enabled"] = is_ai_enabled(membership.subsystem)
        else:
            context["ai_enabled"] = False
        if membership:
            from delayu.menu import annotate_menu

            menu = build_menu_for_membership(membership)
            section, item_name, item_href = annotate_menu(menu, self.request)
            context["menu_json"] = {"menu": menu}
            context["menu_section"] = section
            context["menu_item_name"] = item_name
            page = getattr(self, "page_title", "") or "Раздел"
            crumbs = [{"label": membership.subsystem.name, "url": "/"}]
            if section:
                crumbs.append({"label": section, "url": None})
            if item_name and item_name != page:
                crumbs.append({"label": item_name, "url": item_href or None})
            crumbs.append({"label": page, "url": None})
            context.setdefault("breadcrumbs", crumbs)
            if membership.subsystem.industry_template == "uzhv":
                from django.conf import settings

                context["uzhv_pwa_enabled"] = True
                context["uzhv_vapid_public_key"] = getattr(
                    settings, "UZHV_VAPID_PUBLIC_KEY", ""
                )
        code = getattr(self, "module_code", "") or ""
        match = getattr(self.request, "resolver_match", None)
        url_name = getattr(match, "url_name", "") or ""
        from delayu.module_hints import resolve_hint

        hint = resolve_hint(code, url_name)
        if hint:
            context["module_hint_code"] = hint.pop("badge", code or "Раздел")
            context["module_hint"] = hint
            if user_can(self.request.user, "M78", "change"):
                from django.urls import reverse

                hint_code = url_name or code
                if hint_code:
                    context["module_hint_edit_url"] = (
                        reverse("platform-module-hints") + f"?q={hint_code}"
                    )
        if code and membership and membership.subsystem.primary_color:
            cfg = dict(context.get("TEMPLATE_CONFIG") or {})
            cfg["primary_color"] = membership.subsystem.primary_color
            context["TEMPLATE_CONFIG"] = cfg
        context.setdefault("page_title", getattr(self, "page_title", "") or "Раздел")
        user = getattr(self.request, "user", None)
        if user is not None and user.is_authenticated:
            from delayu.services.user_avatar import avatar_url_for

            context["user_avatar_url"] = avatar_url_for(user)
        return TemplateLayout.init(self, context)


class ModulePermissionMixin(LoginRequiredMixin, PlatformLayoutMixin):
    module_code = ""
    required_action = "view"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not user_can(request.user, self.module_code, self.required_action):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied(f"Нет доступа к {self.module_code}")
        return super().dispatch(request, *args, **kwargs)


class MethodActionPermissionMixin(ModulePermissionMixin):
    """GET — view, POST — create (переопределите action_map при необходимости)."""

    action_map = None

    def dispatch(self, request, *args, **kwargs):
        action_map = self.action_map or {
            "GET": "view",
            "HEAD": "view",
            "OPTIONS": "view",
            "POST": "create",
            "PUT": "change",
            "PATCH": "change",
            "DELETE": "delete",
        }
        action = action_map.get(request.method, self.required_action)
        if not user_can(request.user, self.module_code, action):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied(f"Нет доступа к {self.module_code}")
        return super(ModulePermissionMixin, self).dispatch(request, *args, **kwargs)


class CriticalReauthMixin:
    """#15 — повторный ввод пароля перед критичными операциями."""

    reauth_on_get = False

    def dispatch(self, request, *args, **kwargs):
        if request.method in ("POST", "DELETE") or self.reauth_on_get:
            from delayu.services.reauth import require_reauth_or_redirect

            redir = require_reauth_or_redirect(request)
            if redir:
                return redir
        return super().dispatch(request, *args, **kwargs)


class PlatformAdminRequiredMixin(LoginRequiredMixin):
    """Глобальные настройки платформы — только superuser (контур ЮГИт)."""

    def dispatch(self, request, *args, **kwargs):
        from delayu.services.scope import is_platform_admin, path_requires_platform_admin

        if path_requires_platform_admin(request.path) and not is_platform_admin(
            request.user
        ):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Раздел доступен только администратору платформы")
        return super().dispatch(request, *args, **kwargs)

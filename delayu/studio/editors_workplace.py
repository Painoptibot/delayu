from delayu.studio.common import *  # noqa: F401, F403

class StudioPreviewView(StudioMixin, TemplateView):
    studio_slug = "preview"
    template_name = "platform/studio/preview.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Просмотр как пользователь"
        roles = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        memberships = (
            SubsystemMembership.objects.filter(subsystem=m.subsystem)
            .select_related("user", "role", "organization")
            .order_by("user__username")
        )
        role_id = self.request.GET.get("role")
        user_id = self.request.GET.get("user")
        role = roles.filter(pk=role_id).first() if role_id else roles.first()
        membership = None
        if user_id:
            membership = memberships.filter(user_id=user_id).first()
        elif role:
            membership = memberships.filter(role=role).first()
        if not membership and memberships.exists():
            membership = memberships.first()
            role = membership.role
        include_draft = self.request.GET.get("draft") == "1"
        ctx["roles"] = roles
        ctx["memberships"] = memberships
        ctx["active_role"] = role
        ctx["active_membership"] = membership
        ctx["include_draft"] = include_draft
        if membership:
            preview = studio_admin.preview_as_membership(
                m.subsystem, membership, include_draft=include_draft
            )
            ctx["preview"] = preview
            ctx["preview_json"] = json.dumps(preview, ensure_ascii=False)
        elif role:
            preview = studio_admin.preview_as_role(
                m.subsystem, role, include_draft=include_draft
            )
            ctx["preview"] = preview
            ctx["preview_json"] = json.dumps(preview, ensure_ascii=False)
        return ctx

class StudioDashboardEditorView(StudioMixin, TemplateView):
    module_code = "M85"
    studio_slug = "dashboard"
    template_name = "platform/studio/dashboard_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Конструктор дашборда"
        ctx["widget_catalog"] = studio.DASHBOARD_WIDGETS
        roles = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        role_id = self.request.GET.get("role")
        role = roles.filter(pk=role_id).first() if role_id else roles.first()
        ctx["roles"] = roles
        ctx["active_role"] = role
        widgets = []
        if role:
            raw = studio_admin.role_layout_widgets(
                m.subsystem, role, RoleStudioLayout.Kind.DASHBOARD
            )
            if raw:
                widgets = raw
        if not widgets:
            layout = UserDashboardLayout.objects.filter(
                user=self.request.user, subsystem=m.subsystem, is_default=True
            ).first()
            if layout and layout.widgets:
                widgets = layout.widgets
        if not widgets:
            widgets = [
                {"id": w["id"], "label": w["label"], "w": w["w"], "h": w["h"]}
                for w in studio.DASHBOARD_WIDGETS[:4]
            ]
        ctx["widgets_json"] = json.dumps(widgets, ensure_ascii=False)
        ctx["catalog_json"] = json.dumps(studio.DASHBOARD_WIDGETS, ensure_ascii=False)
        return ctx

class StudioTodayEditorView(StudioMixin, TemplateView):
    module_code = "M08"
    studio_slug = "today"
    template_name = "platform/studio/today_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Конструктор «Мне на сегодня»"
        roles = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        role_id = self.request.GET.get("role")
        role = roles.filter(pk=role_id).first() if role_id else roles.first()
        ctx["roles"] = roles
        ctx["active_role"] = role
        widgets = []
        if role:
            raw = studio_admin.role_layout_widgets(
                m.subsystem, role, RoleStudioLayout.Kind.TODAY
            )
            if raw:
                widgets = raw
        if not widgets:
            widgets = [w["id"] for w in studio.TODAY_WIDGETS]
        ctx["widgets"] = widgets
        ctx["today_catalog"] = studio.TODAY_WIDGETS
        return ctx

class StudioCabinetEditorView(StudioMixin, TemplateView):
    module_code = "M07"
    studio_slug = "cabinet"
    template_name = "platform/studio/cabinet_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Раскладка личного кабинета"
        profile, _ = UserProfile.objects.get_or_create(user=self.request.user)
        prefs = profile.theme_prefs or {}
        widgets = prefs.get("cabinet_widgets") or [w["id"] for w in studio.CABINET_WIDGETS]
        ctx["widget_catalog"] = studio.CABINET_WIDGETS
        ctx["widgets_json"] = json.dumps(widgets, ensure_ascii=False)
        ctx["catalog_json"] = json.dumps(studio.CABINET_WIDGETS, ensure_ascii=False)
        return ctx

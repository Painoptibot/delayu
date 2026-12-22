from delayu.studio.common import *  # noqa: F401, F403

class StudioPermissionsEditorView(StudioMixin, TemplateView):
    module_code = "M02"
    studio_slug = "permissions"
    template_name = "platform/studio/permissions_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Матрица прав"
        roles = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        role_id = self.request.GET.get("role")
        role = roles.filter(pk=role_id).first() if role_id else roles.first()
        ctx["roles"] = roles
        ctx["active_role"] = role
        ctx["modules"] = list(enabled_modules_for_subsystem(m.subsystem))
        matrix = []
        if role:
            from delayu.models import RoleModulePermission
            from delayu.services.role_inheritance import effective_matrix_row

            perms = {
                p.module_id: p
                for p in RoleModulePermission.objects.filter(role=role).select_related("module")
            }
            for mod in ctx["modules"]:
                matrix.append(effective_matrix_row(role, mod, perms.get(mod.id)))
        ctx["matrix_json"] = json.dumps(matrix, ensure_ascii=False)
        ctx["parent_role_options"] = [
            r for r in roles if not role or r.pk != role.pk
        ]
        ctx["presets"] = studio.PERM_PRESETS
        return ctx

class StudioNsiEditorView(StudioMixin, TemplateView):
    module_code = "M73"
    studio_slug = "nsi"
    template_name = "platform/studio/nsi_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Редактор НСИ"
        pk = self.kwargs.get("pk")
        clf = None
        if pk:
            clf = get_object_or_404(NSIClassifier, pk=pk, subsystem=m.subsystem)
        else:
            clf = NSIClassifier.objects.filter(subsystem=m.subsystem).first()
        ctx["classifier"] = clf
        values = []
        if clf:
            values = list(
                clf.values.filter(is_active=True).order_by("sort_order", "name").values(
                    "id", "code", "name", "sort_order"
                )
            )
        ctx["values_json"] = json.dumps(values, ensure_ascii=False)
        ctx["classifiers"] = NSIClassifier.objects.filter(subsystem=m.subsystem).order_by("name")
        ctx["studio_nsi_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_nsi_diff_url"] = reverse("platform-studio-nsi-diff")
        return ctx

class StudioPoliciesEditorView(StudioMixin, TemplateView):
    module_code = "M78"
    studio_slug = "policies"
    template_name = "platform/studio/policies_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        from delayu.forms_exploitation import DataRetentionPolicyForm, SiemExportConfigForm
        from delayu.services.retention import get_or_create_retention_policy, retention_alerts, retention_expired
        from delayu.services.siem_export import get_or_create_siem_config

        ctx["page_title"] = "Политики хранения и SIEM"
        retention = get_or_create_retention_policy(m.subsystem)
        siem = get_or_create_siem_config(m.subsystem)
        ctx["retention_form"] = DataRetentionPolicyForm(instance=retention)
        ctx["siem_form"] = SiemExportConfigForm(instance=siem)
        ctx["retention_alerts"] = retention_alerts(m.subsystem)
        ctx["retention_expired_count"] = retention_expired(m.subsystem)
        ctx["studio_policy_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_policies_diff_url"] = reverse("platform-studio-policies-diff")
        return ctx

    def post(self, request, *args, **kwargs):
        m = _ctx_membership(self)
        from delayu.forms_exploitation import DataRetentionPolicyForm, SiemExportConfigForm
        from delayu.services.retention import get_or_create_retention_policy
        from delayu.services.siem_export import get_or_create_siem_config

        retention = get_or_create_retention_policy(m.subsystem)
        siem = get_or_create_siem_config(m.subsystem)
        kind = request.POST.get("form_kind", "retention")
        if kind == "siem":
            form = SiemExportConfigForm(request.POST, instance=siem)
            if form.is_valid():
                form.save()
                audit.log_action(
                    request.user,
                    m.subsystem,
                    "studio.policies.siem",
                    "SiemExportConfig",
                    siem.pk,
                    request=request,
                )
                messages.success(request, "Настройки SIEM сохранены.")
            else:
                messages.error(request, "Проверьте URL webhook.")
        else:
            form = DataRetentionPolicyForm(request.POST, instance=retention)
            if form.is_valid():
                form.save()
                audit.log_action(
                    request.user,
                    m.subsystem,
                    "studio.policies.retention",
                    "DataRetentionPolicy",
                    retention.pk,
                    request=request,
                )
                messages.success(request, "Политика хранения сохранена.")
            else:
                messages.error(request, "Проверьте поля политики хранения.")
        return redirect("platform-studio-policies")

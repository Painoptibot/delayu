from delayu.studio.common import *  # noqa: F401, F403

class StudioFormBuilderView(StudioMixin, TemplateView):
    module_code = "M74"
    studio_slug = "forms"
    template_name = "platform/studio/form_builder.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Конструктор форм"
        ctx["field_types"] = studio.FORM_FIELD_TYPES
        pk = self.kwargs.get("pk")
        if pk:
            schema = get_object_or_404(FormSchema, pk=pk, subsystem=m.subsystem)
        else:
            schema = FormSchema.objects.filter(subsystem=m.subsystem, target="case").first()
        ctx["schema"] = schema
        ctx["schema_json"] = json.dumps(schema.schema if schema else [], ensure_ascii=False)
        ctx["schemas"] = FormSchema.objects.filter(subsystem=m.subsystem).order_by("target", "code")
        ctx["nsi_classifiers"] = NSIClassifier.objects.filter(subsystem=m.subsystem, is_active=True)
        from delayu.models import RegistryType

        ctx["registries_json"] = json.dumps(
            [
                {"code": r.code, "name": r.name}
                for r in RegistryType.objects.filter(subsystem=m.subsystem, is_active=True).order_by(
                    "name"
                )
            ],
            ensure_ascii=False,
        )
        ctx["field_library_json"] = json.dumps(studio.FIELD_LIBRARY_BLOCKS, ensure_ascii=False)
        ctx["studio_form_diff_url"] = reverse("platform-studio-form-diff")
        ctx["studio_form_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        return ctx

class StudioBpmEditorView(StudioMixin, TemplateView):
    module_code = "M33"
    studio_slug = "bpm"
    template_name = "platform/studio/bpm_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "BPMN-редактор"
        ctx["node_types"] = studio.BPM_NODE_TYPES
        pk = self.kwargs.get("pk")
        tpl = None
        if pk:
            tpl = get_object_or_404(BPMTemplate, pk=pk, subsystem=m.subsystem)
        else:
            tpl = BPMTemplate.objects.filter(subsystem=m.subsystem).first()
        ctx["template"] = tpl
        diagram = tpl.diagram if tpl and tpl.diagram else {"nodes": [], "edges": []}
        ctx["diagram_json"] = json.dumps(diagram, ensure_ascii=False)
        ctx["templates"] = BPMTemplate.objects.filter(subsystem=m.subsystem).order_by("code")
        ctx["form_schemas_json"] = json.dumps(
            [
                {"code": s.code, "name": s.name or s.code}
                for s in FormSchema.objects.filter(subsystem=m.subsystem, is_active=True).order_by(
                    "target", "code"
                )
            ],
            ensure_ascii=False,
        )
        roles = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        ctx["roles_json"] = json.dumps(
            [{"code": r.code, "name": r.name} for r in roles], ensure_ascii=False
        )
        if tpl:
            from delayu.services.bpm_metrics import template_node_metrics

            ctx["node_metrics_json"] = json.dumps(
                template_node_metrics(tpl), ensure_ascii=False
            )
        else:
            ctx["node_metrics_json"] = "{}"
        ctx["studio_bpm_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_bpm_diff_url"] = reverse("platform-studio-bpm-diff")
        return ctx

class StudioMenuEditorView(StudioMixin, TemplateView):
    studio_slug = "menu"
    template_name = "platform/studio/menu_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Конструктор меню"
        layout = studio_admin.draft_value(m.subsystem, "menu")
        ctx["layout_json"] = json.dumps(studio.normalize_menu_layout(layout), ensure_ascii=False)
        ctx["menu_is_draft"] = "menu" in (m.subsystem.studio_draft or {})
        ctx["all_items"] = studio.flat_menu_items()
        ctx["all_items_json"] = json.dumps(ctx["all_items"], ensure_ascii=False)
        roles = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        ctx["roles_json"] = json.dumps(
            [{"code": r.code, "name": r.name} for r in roles], ensure_ascii=False
        )
        ctx["badge_options_json"] = json.dumps(studio.MENU_BADGE_OPTIONS, ensure_ascii=False)
        ctx["studio_menu_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_menu_diff_url"] = reverse("platform-studio-menu-diff")
        return ctx

class StudioCorrespondenceEditorView(StudioMixin, TemplateView):
    module_code = "M27"
    studio_slug = "correspondence"
    template_name = "platform/studio/correspondence_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Маршрут корреспонденции"
        wf = studio_admin.draft_value(m.subsystem, "correspondence")
        ctx["workflow_json"] = json.dumps(wf, ensure_ascii=False)
        ctx["corr_is_draft"] = "correspondence" in (m.subsystem.studio_draft or {})
        ctx["step_catalog"] = studio.CORR_WORKFLOW_STEPS
        ctx["studio_corr_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_corr_diff_url"] = reverse("platform-studio-correspondence-diff")
        return ctx

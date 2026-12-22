from delayu.studio.common import *  # noqa: F401, F403

class StudioPrintEditorView(StudioMixin, TemplateView):
    module_code = "M29"
    studio_slug = "print"
    template_name = "platform/studio/print_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "WYSIWYG печатных форм"
        ctx["variables"] = studio.PRINT_VARIABLES
        pk = self.kwargs.get("pk")
        tpl = None
        if pk:
            tpl = get_object_or_404(PrintTemplate, pk=pk, subsystem=m.subsystem)
        else:
            tpl = PrintTemplate.objects.filter(subsystem=m.subsystem).first()
        ctx["template"] = tpl
        ctx["templates"] = PrintTemplate.objects.filter(subsystem=m.subsystem).order_by("code")
        ctx["studio_print_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_print_diff_url"] = reverse("platform-studio-print-diff")
        return ctx

class StudioIntegrationEditorView(StudioMixin, TemplateView):
    module_code = "M42"
    studio_slug = "integration"
    template_name = "platform/studio/integration_editor.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Pipeline интеграций"
        ctx["node_types"] = studio.INTEGRATION_PIPELINE_NODES
        pk = self.kwargs.get("pk")
        ep = None
        if pk:
            ep = get_object_or_404(IntegrationEndpoint, pk=pk, subsystem=m.subsystem)
        else:
            ep = IntegrationEndpoint.objects.filter(subsystem=m.subsystem).first()
        ctx["endpoint"] = ep
        pipeline = (ep.config or {}).get("pipeline") if ep else {"nodes": [], "edges": []}
        ctx["pipeline_json"] = json.dumps(pipeline or {"nodes": [], "edges": []}, ensure_ascii=False)
        ctx["endpoints"] = IntegrationEndpoint.objects.filter(subsystem=m.subsystem).order_by("code")
        ctx["studio_int_revisions"] = StudioConfigRevision.objects.filter(
            subsystem=m.subsystem
        ).order_by("-created_at")[:12]
        ctx["studio_int_diff_url"] = reverse("platform-studio-integration-diff")
        return ctx

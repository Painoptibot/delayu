from delayu.studio.common import *  # noqa: F401, F403

class StudioHubView(StudioMixin, TemplateView):
    studio_slug = "hub"
    template_name = "platform/studio/hub.html"

    def get(self, request, *args, **kwargs):
        from delayu.services.studio_setup import should_auto_launch_setup

        membership = _ctx_membership(self)
        if (
            should_auto_launch_setup(membership.subsystem)
            and request.GET.get("skip_setup") != "1"
        ):
            return redirect(reverse("platform-studio-setup"))
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        ctx["page_title"] = "Студия ДелаЮ"
        ctx["breadcrumbs"] = [{"label": "Студия ДелаЮ", "url": None}]
        checks = studio_admin.subsystem_health_checks(m.subsystem)
        ctx["studio_health_checks"] = checks
        ctx["studio_health_summary"] = studio_admin.health_summary(checks)
        pinned_ids = set(studio_admin.get_pinned_revision_ids(m.subsystem))
        tag_map = studio_admin.get_revision_tags_map(m.subsystem)
        rev_qs = list(
            StudioConfigRevision.objects.filter(subsystem=m.subsystem).select_related(
                "published_by"
            )
        )
        rev_tag_filter = (self.request.GET.get("rev_tag") or "").strip().lower()
        rev_q_filter = (self.request.GET.get("rev_q") or "").strip().lower()
        if rev_tag_filter:
            matching = {
                rid
                for rid, tags in tag_map.items()
                if any(t.lower() == rev_tag_filter for t in tags)
            }
            rev_qs = [r for r in rev_qs if r.pk in matching]
        if rev_q_filter:
            rev_qs = [
                r
                for r in rev_qs
                if rev_q_filter in (r.comment or "").lower()
                or rev_q_filter in (r.version_label or "").lower()
                or any(rev_q_filter in t.lower() for t in tag_map.get(r.pk, []))
            ]
        rev_qs.sort(key=lambda r: (0 if r.pk in pinned_ids else 1, -r.pk))
        for rev in rev_qs[:8]:
            rev.studio_tags = tag_map.get(rev.pk, [])
        ctx["studio_revisions"] = rev_qs[:8]
        ctx["studio_revision_tag_list"] = studio_admin.list_revision_tags(m.subsystem)
        ctx["studio_revision_tag_filter"] = rev_tag_filter
        ctx["studio_revision_q_filter"] = rev_q_filter
        ctx["studio_default_publish_tags"] = studio_admin.get_default_publish_tags(m.subsystem)
        ctx["studio_pending_publish_tags"] = studio_admin.get_pending_publish_tags(m.subsystem)
        ctx["studio_publish_tag_suggestions"] = studio_admin.list_publish_tag_suggestions(
            m.subsystem
        )
        ctx["studio_has_draft"] = m.subsystem.studio_has_draft
        ctx["studio_config_version"] = m.subsystem.config_version or "—"
        ctx["studio_published_at"] = m.subsystem.published_at
        ctx["studio_audit_url"] = reverse("platform-audit") + "?action=studio."
        ctx["studio_compare_url"] = reverse("platform-studio-revision-compare")
        ctx["studio_restore_url"] = reverse("platform-studio-revision-restore")
        ctx["studio_blueprint_url"] = reverse("platform-studio-blueprint-apply")
        ctx["studio_blueprint_preview_url"] = reverse("platform-studio-blueprint-preview")
        ctx["studio_blueprints"] = studio.STUDIO_BLUEPRINTS
        ctx["studio_roles"] = Role.objects.filter(subsystem=m.subsystem).order_by("name")
        ctx["studio_blueprints_enriched"] = [
            {
                **bp,
                "role_codes": sorted(
                    {
                        row.get("role_code")
                        for row in bp.get("role_layouts") or []
                        if row.get("role_code")
                    }
                ),
            }
            for bp in studio.STUDIO_BLUEPRINTS
        ]
        from delayu.models_business import AuditLog

        ctx["studio_clone_log"] = list(
            AuditLog.objects.filter(
                subsystem=m.subsystem, action__in=("studio.clone_config", "studio.clone_import")
            )
            .select_related("user")
            .order_by("-created_at")[:6]
        )
        from delayu.services.studio_setup import setup_progress

        ctx["studio_setup"] = setup_progress(m.subsystem)
        ctx["studio_setup_url"] = reverse("platform-studio-setup")
        ctx["studio_clone_url"] = reverse("platform-studio-clone")
        ctx["studio_schedule_url"] = reverse("platform-studio-schedule-publish")
        ctx["studio_package_diff_url"] = reverse("platform-studio-package-diff")
        ctx["studio_package_validate_url"] = reverse("platform-studio-package-validate")
        ctx["studio_blueprint_validate_url"] = reverse("platform-studio-blueprint-validate")
        ctx["studio_audit_export_url"] = reverse("platform-studio-audit-export")
        ctx["studio_forced_export_url"] = reverse("platform-studio-forced-audit-export")
        ctx["studio_compliance_export_url"] = reverse("platform-studio-compliance-export")
        ctx["studio_compliance_schedule_url"] = reverse("platform-studio-compliance-schedule")
        ctx["studio_summary_url"] = reverse("platform-studio-summary")
        ctx["studio_compare_export_url"] = reverse("platform-studio-revision-compare-export")
        ctx["studio_activity_url"] = reverse("platform-studio-activity")
        ctx["studio_activity_export_url"] = reverse("platform-studio-activity-export")
        ctx["studio_revision_prune_url"] = reverse("platform-studio-revision-prune")
        ctx["studio_revision_pin_url"] = reverse("platform-studio-revision-pin")
        ctx["studio_revision_meta_url"] = reverse("platform-studio-revision-meta")
        ctx["studio_revision_bulk_tags_url"] = reverse("platform-studio-revision-bulk-tags")
        ctx["studio_revisions_list_url"] = reverse("platform-studio-revisions-list")
        ctx["studio_activity_notify_url"] = reverse("platform-studio-activity-notify")
        ctx["studio_activity_schedule_url"] = reverse("platform-studio-activity-schedule")
        ctx["studio_blueprint_compare_url"] = reverse("platform-studio-blueprint-compare")
        ctx["studio_blueprint_compare_live_url"] = reverse("platform-studio-blueprint-compare-live")
        ctx["studio_blueprint_package_compare_url"] = reverse("platform-studio-blueprint-package-compare")
        ctx["studio_schedule_dry_run_url"] = reverse("platform-studio-schedule-dry-run")
        ctx["studio_publish_dry_run_url"] = reverse("platform-studio-publish-dry-run")
        ctx["studio_publish_default_tags_url"] = reverse("platform-studio-publish-default-tags")
        ctx["studio_clear_pending_tags_url"] = reverse("platform-studio-clear-pending-tags")
        ctx["studio_restore_dry_run_url"] = reverse("platform-studio-revision-restore-dry-run")
        audit_action = self.request.GET.get("audit_action", "").strip()
        forced_only = self.request.GET.get("forced") == "1"
        audit_rev_tag = (self.request.GET.get("audit_rev_tag") or "").strip()
        audit_qs = AuditLog.objects.filter(
            subsystem=m.subsystem, action__startswith="studio."
        )
        if audit_action:
            audit_qs = audit_qs.filter(action=audit_action)
        if forced_only:
            audit_qs = audit_qs.filter(payload__forced=True)
        if audit_rev_tag:
            audit_qs = studio_admin.filter_studio_audit_by_revision_tag(
                audit_qs, m.subsystem, audit_rev_tag
            )
        ctx["studio_audit_log"] = list(audit_qs.select_related("user").order_by("-created_at")[:12])
        ctx["studio_audit_filter"] = audit_action
        ctx["studio_audit_forced_only"] = forced_only
        ctx["studio_audit_rev_tag"] = audit_rev_tag
        ctx["studio_audit_actions"] = STUDIO_AUDIT_ACTIONS
        export_action = audit_action or "studio."
        from urllib.parse import urlencode

        export_params = {"action": export_action}
        if forced_only:
            export_params["forced"] = "1"
        if audit_rev_tag:
            export_params["audit_rev_tag"] = audit_rev_tag
        ctx["studio_audit_export_filtered_url"] = (
            reverse("platform-studio-audit-export") + "?" + urlencode(export_params)
        )
        ctx["studio_stats"] = studio_admin.studio_summary(m.subsystem)
        rev_export_url = reverse("platform-studio-revisions-export")
        export_params = {}
        if rev_tag_filter:
            export_params["tag"] = rev_tag_filter
        if rev_q_filter:
            export_params["q"] = rev_q_filter
        if export_params:
            rev_export_url += "?" + urlencode(export_params)
        ctx["studio_revisions_export_url"] = rev_export_url
        ctx["studio_revisions_pinned_export_url"] = (
            reverse("platform-studio-revisions-export") + "?" + urlencode({"pinned": "1"})
        )
        ctx["studio_pinned_revision_ids"] = set(studio_admin.get_pinned_revision_ids(m.subsystem))
        from delayu.services.studio_activity import build_studio_activity_digest
        from delayu.services.studio_activity_schedule import get_activity_digest_schedule

        from delayu.services.studio_compliance_schedule import get_compliance_export_schedule

        ctx["studio_activity_digest"] = build_studio_activity_digest(m.subsystem, days=7, limit=8)
        ctx["studio_activity_digest_schedule"] = get_activity_digest_schedule(m.subsystem)
        ctx["studio_compliance_export_schedule"] = get_compliance_export_schedule(m.subsystem)
        checks = ctx.get("studio_health_checks") or studio_admin.subsystem_health_checks(m.subsystem)
        for check in checks:
            url_name = check.get("url_name")
            if url_name:
                try:
                    check["url"] = reverse(url_name)
                except Exception:
                    check["url"] = ""
        ctx["studio_health_checks"] = checks
        ctx["studio_forced_log"] = list(
            AuditLog.objects.filter(
                subsystem=m.subsystem,
                action__in=("studio.import", "studio.restore"),
            )
            .filter(payload__forced=True)
            .select_related("user")
            .order_by("-created_at")[:10]
        )
        from delayu.services.studio_publish_schedule import get_scheduled_publish

        sched = get_scheduled_publish(m.subsystem)
        if sched:
            sched = dict(sched)
            explicit = sched.get("tags") if isinstance(sched.get("tags"), list) else None
            sched["publish_tags_preview"] = studio_admin.preview_publish_tags(
                m.subsystem, explicit
            )["merged"]
        ctx["studio_scheduled_publish"] = sched
        ctx["studio_clone_targets"] = [
            {
                "code": row["subsystem__code"],
                "name": row["subsystem__name"],
            }
            for row in SubsystemMembership.objects.filter(user=self.request.user)
            .exclude(subsystem_id=m.subsystem_id)
            .order_by("subsystem__name")
            .values("subsystem__code", "subsystem__name")
        ]
        ctx["studio_revisions_json"] = json.dumps(
            [
                {
                    "id": r.pk,
                    "version": r.version_label,
                    "created_at": r.created_at.strftime("%d.%m.%Y %H:%M"),
                    "comment": r.comment or "",
                }
                for r in ctx["studio_revisions"]
            ],
            ensure_ascii=False,
        )
        return ctx

class StudioSetupWizardView(StudioMixin, TemplateView):
    studio_slug = "setup"
    template_name = "platform/studio/setup_wizard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        m = _ctx_membership(self)
        from delayu.services.studio_setup import setup_progress

        ctx["page_title"] = "Первичная настройка"
        ctx["breadcrumbs"] = [
            {"label": "Студия ДелаЮ", "url": reverse("platform-studio")},
            {"label": "Первичная настройка", "url": None},
        ]
        ctx["studio_setup"] = setup_progress(m.subsystem)
        ctx["studio_setup_api_url"] = reverse("platform-studio-setup-api")
        ctx["studio_blueprints"] = studio.STUDIO_BLUEPRINTS
        return ctx

class StudioSetupApiView(StudioMixin, View):
    """Действия мастера первичной настройки."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)

        action = payload.get("action", "")
        from delayu.services import studio_setup

        if action == "dismiss":
            studio_setup.dismiss_setup_wizard(m.subsystem)
            return JsonResponse({"ok": True, **studio_setup.setup_progress(m.subsystem)})

        if action == "mark":
            step_id = payload.get("step_id", "")
            if not step_id:
                return JsonResponse({"ok": False, "error": "step_id required"}, status=400)
            return JsonResponse(
                {"ok": True, **studio_setup.mark_setup_step(m.subsystem, step_id)}
            )

        if action == "blueprint":
            blueprint_id = payload.get("blueprint_id") or "operator_daily"
            try:
                result = studio_admin.apply_blueprint(m.subsystem, blueprint_id)
            except ValueError:
                return JsonResponse({"ok": False, "error": "unknown blueprint"}, status=400)
            studio_setup.mark_setup_step(m.subsystem, "blueprint")
            m.subsystem.refresh_from_db()
            return JsonResponse(
                {
                    "ok": True,
                    "result": result,
                    **studio_setup.setup_progress(m.subsystem),
                }
            )

        if action == "publish":
            if not m.subsystem.studio_has_draft:
                return JsonResponse({"ok": False, "error": "Нет черновика для публикации"}, status=400)
            rev = studio_admin.publish_studio_draft(
                m.subsystem, request.user, comment="Мастер первичной настройки"
            )
            studio_setup.mark_setup_step(m.subsystem, "publish")
            return JsonResponse(
                {
                    "ok": True,
                    "version": rev.version_label,
                    **studio_setup.setup_progress(m.subsystem),
                }
            )

        if action == "smev_stub":
            ep = studio_setup.ensure_smev_stub_endpoint(m.subsystem)
            studio_setup.mark_setup_step(m.subsystem, "integrations")
            return JsonResponse(
                {
                    "ok": True,
                    "endpoint_id": ep.pk,
                    "code": ep.code,
                    **studio_setup.setup_progress(m.subsystem),
                }
            )

        return JsonResponse({"ok": False, "error": "unknown action"}, status=400)

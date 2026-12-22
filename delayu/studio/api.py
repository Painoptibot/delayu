from delayu.studio.common import *  # noqa: F401, F403

class StudioSaveApiView(StudioMixin, View):
    """Универсальное API сохранения конструкторов."""

    def post(self, request, editor):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)

        if editor == "forms":
            if not user_can(request.user, "M74", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            schema_id = payload.get("schema_id")
            schema = get_object_or_404(FormSchema, pk=schema_id, subsystem=m.subsystem)
            schema.schema = payload.get("schema") or []
            schema.save(update_fields=["schema", "updated_at"])
            sync_registry_form_schema(schema)
        elif editor == "bpm":
            if not user_can(request.user, "M33", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            tpl = get_object_or_404(BPMTemplate, pk=payload["template_id"], subsystem=m.subsystem)
            diagram = payload.get("diagram") or {}
            tpl.diagram = diagram
            tpl.steps = studio.diagram_to_bpm_steps(diagram)
            tpl.save(update_fields=["diagram", "steps"])
        elif editor == "menu":
            layout = studio.normalize_menu_layout(payload.get("layout") or [])
            studio_admin.save_draft(m.subsystem, "menu", layout)
        elif editor == "dashboard":
            widgets = payload.get("widgets") or []
            role_id = payload.get("role_id")
            if role_id:
                role = get_object_or_404(Role, pk=role_id, subsystem=m.subsystem)
                studio_admin.save_role_layout(
                    m.subsystem, role, RoleStudioLayout.Kind.DASHBOARD, widgets
                )
            else:
                layout, _ = UserDashboardLayout.objects.get_or_create(
                    user=request.user,
                    subsystem=m.subsystem,
                    name="Студия",
                    defaults={"is_default": True, "widgets": widgets},
                )
                layout.widgets = widgets
                layout.is_default = True
                layout.save(update_fields=["widgets", "is_default", "updated_at"])
        elif editor == "today":
            if not user_can(request.user, "M08", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            widgets = payload.get("widgets") or []
            role_id = payload.get("role_id")
            if not role_id:
                return JsonResponse({"ok": False, "error": "role_id required"}, status=400)
            role = get_object_or_404(Role, pk=role_id, subsystem=m.subsystem)
            studio_admin.save_role_layout(
                m.subsystem, role, RoleStudioLayout.Kind.TODAY, widgets
            )
        elif editor == "correspondence":
            studio_admin.save_draft(
                m.subsystem, "correspondence", payload.get("workflow") or {}
            )
        elif editor == "print":
            if not user_can(request.user, "M29", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            tpl = get_object_or_404(PrintTemplate, pk=payload["template_id"], subsystem=m.subsystem)
            tpl.body = payload.get("body") or ""
            tpl.save(update_fields=["body"])
        elif editor == "permissions":
            if not user_can(request.user, "M02", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            role = get_object_or_404(Role, pk=payload["role_id"], subsystem=m.subsystem)
            parent_id = payload.get("parent_role_id")
            if parent_id:
                parent = get_object_or_404(Role, pk=parent_id, subsystem=m.subsystem)
                if parent.pk == role.pk:
                    return JsonResponse({"ok": False, "error": "self_parent"}, status=400)
                role.parent_role = parent
            else:
                role.parent_role = None
            role.save(update_fields=["parent_role"])
            from delayu.models import ModuleCatalog, RoleModulePermission

            modules = {mod.code: mod for mod in enabled_modules_for_subsystem(m.subsystem)}
            for row in payload.get("matrix") or []:
                mod = modules.get(row.get("code"))
                if not mod:
                    continue
                own = row.get("own") or row
                if not any(
                    own.get(a)
                    for a in (
                        "view",
                        "create",
                        "change",
                        "delete",
                        "view_pii",
                        "export_pii",
                        "approve",
                        "sign",
                        "archive",
                        "bulk",
                    )
                ):
                    RoleModulePermission.objects.filter(role=role, module=mod).delete()
                    continue
                RoleModulePermission.objects.update_or_create(
                    role=role,
                    module=mod,
                    defaults={
                        "can_view": own.get("view", False),
                        "can_create": own.get("create", False),
                        "can_change": own.get("change", False),
                        "can_delete": own.get("delete", False),
                        "can_view_pii": own.get("view_pii", False),
                        "can_export_pii": own.get("export_pii", False),
                        "can_approve": own.get("approve", False),
                        "can_sign": own.get("sign", False),
                        "can_archive": own.get("archive", False),
                        "can_bulk": own.get("bulk", False),
                    },
                )
        elif editor == "nsi":
            if not user_can(request.user, "M73", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            clf = get_object_or_404(NSIClassifier, pk=payload["classifier_id"], subsystem=m.subsystem)
            for idx, row in enumerate(payload.get("values") or [], start=1):
                NSIValue.objects.filter(pk=row["id"], classifier=clf).update(
                    sort_order=idx, name=row.get("name", ""), code=row.get("code", "")
                )
        elif editor == "integration":
            if not user_can(request.user, "M42", "change"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            ep = get_object_or_404(IntegrationEndpoint, pk=payload["endpoint_id"], subsystem=m.subsystem)
            cfg = dict(ep.config or {})
            cfg["pipeline"] = payload.get("pipeline") or {}
            smev_cfg = payload.get("smev_config")
            if isinstance(smev_cfg, dict) and ep.endpoint_type == IntegrationEndpoint.EndpointType.SMEV:
                for key in (
                    "transport",
                    "url",
                    "test_mode",
                    "client_id",
                    "smev_version",
                    "http_timeout",
                ):
                    if key in smev_cfg:
                        cfg[key] = smev_cfg[key]
            ep.config = cfg
            ep.save(update_fields=["config"])
        elif editor == "cabinet":
            profile, _ = UserProfile.objects.get_or_create(user=request.user)
            prefs = dict(profile.theme_prefs or {})
            prefs["cabinet_widgets"] = payload.get("widgets") or []
            profile.theme_prefs = prefs
            profile.save(update_fields=["theme_prefs", "updated_at"])
        else:
            return JsonResponse({"ok": False, "error": "unknown editor"}, status=400)

        m.subsystem.refresh_from_db()
        audit.log_action(
            request.user,
            m.subsystem,
            f"studio.save.{editor}",
            "Studio",
            editor,
            payload={"keys": list(payload.keys())},
            request=request,
        )
        draft_editors = {"menu", "correspondence"}
        return JsonResponse(
            {
                "ok": True,
                "draft": editor in draft_editors,
                "has_draft": m.subsystem.studio_has_draft,
            }
        )

class StudioPublishApiView(StudioMixin, View):
    """Публикация черновика меню/СЭД и создание ревизии."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)

        if not m.subsystem.studio_has_draft:
            revision = StudioConfigRevision.objects.create(
                subsystem=m.subsystem,
                version_label=studio_admin.next_version_label(m.subsystem),
                snapshot=studio_admin.capture_snapshot(m.subsystem),
                comment=(payload.get("comment") or "Снимок без черновика").strip()[:255],
                published_by=request.user,
            )
            m.subsystem.config_version = revision.version_label
            m.subsystem.published_at = revision.created_at
            m.subsystem.save(update_fields=["config_version", "published_at", "updated_at"])
            from delayu.services.studio_publish_events import on_studio_config_published

            on_studio_config_published(
                m.subsystem,
                revision,
                request.user,
                comment=payload.get("comment") or "Снимок без черновика",
                source="snapshot",
            )
            publish_tags = payload.get("tags") if "tags" in payload else None
            final_tags = studio_admin.merge_publish_tags(m.subsystem, publish_tags)
            if final_tags:
                studio_admin.set_revision_tags(m.subsystem, revision.pk, final_tags)
            studio_admin.clear_pending_publish_tags(m.subsystem)
        else:
            revision = studio_admin.publish_studio_draft(
                m.subsystem,
                request.user,
                comment=payload.get("comment") or "",
                tags=payload.get("tags") if "tags" in payload else None,
            )

        tag_list = studio_admin.get_revision_tags_map(m.subsystem).get(revision.pk, [])

        m.subsystem.refresh_from_db()
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.publish",
            "StudioConfigRevision",
            revision.pk,
            payload={"version": revision.version_label},
            request=request,
        )
        return JsonResponse(
            {
                "ok": True,
                "version": revision.version_label,
                "has_draft": m.subsystem.studio_has_draft,
                "tags": tag_list,
            }
        )

class StudioPublishDryRunApiView(StudioMixin, View):
    """Предпросмотр diff черновик vs опубликованное перед публикацией."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            payload = {}
        tags = payload.get("tags")
        if tags is not None and not isinstance(tags, list):
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            else:
                tags = []
        try:
            result = studio_admin.dry_run_publish(m.subsystem, tags=tags)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        if result.get("ok"):
            audit.log_action(
                request.user,
                m.subsystem,
                "studio.dry_run.publish",
                "Subsystem",
                m.subsystem.pk,
                payload={
                    "draft_sections": result.get("draft_sections"),
                    "changed_sections": (result.get("diff") or {}).get("changed_sections"),
                    "next_version": result.get("next_version"),
                    "publish_tags": result.get("publish_tags"),
                },
                request=request,
            )
        return JsonResponse(result)

class StudioAuditExportView(StudioMixin, View):
    """CSV журнала действий Студии (studio.*)."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.audit import export_studio_audit_csv

        mask = request.GET.get("mask_pii") == "1"
        action = request.GET.get("action", "studio.").strip() or "studio."
        forced_only = request.GET.get("forced") == "1"
        revision_tag = request.GET.get("audit_rev_tag", "").strip()
        return export_studio_audit_csv(
            m.subsystem,
            action=action,
            mask_pii=mask,
            forced_only=forced_only,
            revision_tag=revision_tag,
        )

class StudioForcedAuditExportView(StudioMixin, View):
    """CSV журнала принудительных импортов и откатов."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.audit import export_studio_forced_audit_csv

        mask = request.GET.get("mask_pii") == "1"
        return export_studio_forced_audit_csv(m.subsystem, mask_pii=mask)

class StudioComplianceExportView(StudioMixin, View):
    """ZIP compliance-пакет: конфигурация + журнал studio.*."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.audit import export_studio_compliance_package
        from delayu.services.studio_publish_events import on_studio_compliance_exported

        mask = request.GET.get("mask_pii") == "1"
        revision_tag = request.GET.get("tag", "").strip()
        resp = export_studio_compliance_package(
            m.subsystem, mask_pii=mask, revision_tag=revision_tag
        )
        stamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
        filename = f"studio-compliance-{m.subsystem.code}-{stamp}.zip"
        on_studio_compliance_exported(
            m.subsystem,
            request.user,
            filename=filename,
            size=len(resp.content),
            source="manual",
            mask_pii=mask,
            revision_tag=revision_tag,
        )
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.compliance_export",
            "Subsystem",
            m.subsystem.pk,
            payload={
                "filename": filename,
                "size": len(resp.content),
                "mask_pii": mask,
                "revision_tag": revision_tag or None,
            },
            request=request,
        )
        return resp

class StudioDiscardDraftApiView(StudioMixin, View):
    def post(self, request):
        m = _ctx_membership(self)
        studio_admin.discard_studio_draft(m.subsystem)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.discard_draft",
            "Subsystem",
            m.subsystem.pk,
            request=request,
        )
        return JsonResponse({"ok": True, "has_draft": False})

class StudioBpmSimulateApiView(StudioMixin, View):
    module_code = "M33"

    def post(self, request):
        from delayu.services.bpm_simulator import simulate_diagram

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        diagram = payload.get("diagram") or {}
        result = simulate_diagram(diagram, hours_per_task=int(payload.get("hours_per_task") or 8))
        return JsonResponse(result)

class StudioBpmMetricsApiView(StudioMixin, View):
    module_code = "M33"

    def get(self, request):
        from delayu.services.bpm_metrics import template_node_metrics

        m = _ctx_membership(self)
        tpl_id = request.GET.get("template_id")
        if not tpl_id:
            return JsonResponse({"ok": False, "error": "template_id required"}, status=400)
        tpl = get_object_or_404(BPMTemplate, pk=tpl_id, subsystem=m.subsystem)
        return JsonResponse({"ok": True, "metrics": template_node_metrics(tpl)})

class StudioExportConfigView(StudioMixin, View):
    def get(self, request):
        m = _ctx_membership(self)
        package = studio_admin.export_config_package(m.subsystem)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.export",
            "Subsystem",
            m.subsystem.pk,
            request=request,
        )
        body = json.dumps(package, ensure_ascii=False, indent=2)
        filename = f"delayu-{m.subsystem.code}-config.json"
        resp = HttpResponse(body, content_type="application/json; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp

class StudioImportConfigApiView(StudioMixin, View):
    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_package_validate import validate_config_package

        validation = validate_config_package(payload)
        if not validation["ok"]:
            return JsonResponse(
                {
                    "ok": False,
                    "error": "; ".join(validation["errors"]),
                    "validation": validation,
                },
                status=400,
            )
        from delayu.services.studio_import_risk import ImportRiskError

        to_draft = payload.get("to_draft", True) is not False
        force = payload.get("force") is True
        try:
            stats = studio_admin.import_config_package(
                m.subsystem, payload, to_draft=to_draft, force=force
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        except ImportRiskError as exc:
            return JsonResponse(
                {
                    "ok": False,
                    "error": str(exc),
                    "blocked": True,
                    "risk": exc.risk,
                },
                status=409,
            )
        if force and stats.get("import_risk", {}).get("blocked"):
            from delayu.services.studio_forced_import import notify_studio_forced_import

            notify_studio_forced_import(
                m.subsystem, request.user, stats["import_risk"], action="import"
            )
        m.subsystem.refresh_from_db()
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.import",
            "Subsystem",
            m.subsystem.pk,
            payload={
                "stats": stats,
                "warnings": validation.get("warnings") or [],
                "forced": force and bool(stats.get("import_risk", {}).get("blocked")),
            },
            request=request,
        )
        return JsonResponse(
            {
                "ok": True,
                "stats": stats,
                "has_draft": m.subsystem.studio_has_draft,
                "validation": validation,
            }
        )

class StudioPackageValidateApiView(StudioMixin, View):
    """Валидация пакета конфигурации без импорта."""

    def post(self, request):
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_package_validate import validate_config_package

        result = validate_config_package(payload)
        return JsonResponse(result)

class StudioBlueprintValidateApiView(StudioMixin, View):
    """Валидация JSON шаблона delayu-blueprint без применения."""

    def post(self, request):
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_package_validate import validate_blueprint_package

        result = validate_blueprint_package(payload)
        return JsonResponse(result)

class StudioIntegrationDryRunApiView(StudioMixin, View):
    module_code = "M42"

    def post(self, request):
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_integration import dry_run_pipeline

        result = dry_run_pipeline(
            payload.get("pipeline") or {},
            sample=payload.get("sample"),
        )
        return JsonResponse(result)

class StudioIntegrationRunApiView(StudioMixin, View):
    """Runtime-прогон pipeline (СМЭВ через очередь интеграций)."""

    module_code = "M42"

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_integration import run_pipeline

        endpoint = None
        ep_id = payload.get("endpoint_id")
        if ep_id:
            endpoint = IntegrationEndpoint.objects.filter(
                pk=int(ep_id), subsystem=m.subsystem
            ).first()
        result = run_pipeline(
            payload.get("pipeline") or {},
            sample=payload.get("sample"),
            mode=payload.get("mode") or "runtime",
            endpoint=endpoint,
        )
        if result.get("ok"):
            audit.log_action(
                request.user,
                m.subsystem,
                "studio.integration.runtime",
                "IntegrationEndpoint",
                endpoint.pk if endpoint else "",
                payload={"mode": result.get("mode")},
                request=request,
            )
        return JsonResponse(result)

class StudioRevisionCompareApiView(StudioMixin, View):
    """Сравнение двух ревизий или ревизии с текущим снимком."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_revision_compare import compare_snapshots_detailed

        rev_a = request.GET.get("a", "").strip()
        rev_b = request.GET.get("b", "").strip()
        if not rev_a or not rev_b:
            return JsonResponse({"ok": False, "error": "a and b required"}, status=400)

        def load_snapshot(token: str) -> dict:
            if token == "live":
                return studio_admin.capture_snapshot(m.subsystem)
            if token == "draft":
                return studio_admin.effective_snapshot(m.subsystem, include_draft=True)
            rev = get_object_or_404(
                StudioConfigRevision, pk=int(token), subsystem=m.subsystem
            )
            return rev.snapshot or {}

        try:
            before = load_snapshot(rev_a)
            after = load_snapshot(rev_b)
        except ValueError:
            return JsonResponse({"ok": False, "error": "invalid id"}, status=400)
        result = compare_snapshots_detailed(before, after)
        result["a"] = rev_a
        result["b"] = rev_b
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.compare_revisions",
            "StudioConfigRevision",
            "",
            payload={
                "a": rev_a,
                "b": rev_b,
                "changed_sections": result.get("changed_sections"),
                "has_detail_changes": result.get("has_detail_changes"),
            },
            request=request,
        )
        return JsonResponse(result)

class StudioSummaryApiView(StudioMixin, View):
    """JSON-сводка состояния Студии."""

    def get(self, request):
        m = _ctx_membership(self)
        return JsonResponse(studio_admin.studio_summary(m.subsystem))

class StudioRevisionExportView(StudioMixin, View):
    """Экспорт JSON одной ревизии."""

    def get(self, request, revision_id: int):
        m = _ctx_membership(self)
        rev = get_object_or_404(
            StudioConfigRevision, pk=int(revision_id), subsystem=m.subsystem
        )
        package = studio_admin.export_revision_package(rev)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.export_revision",
            "StudioConfigRevision",
            rev.pk,
            payload={"version": rev.version_label},
            request=request,
        )
        body = json.dumps(package, ensure_ascii=False, indent=2)
        filename = f"delayu-{m.subsystem.code}-rev-{rev.version_label}.json"
        resp = HttpResponse(body, content_type="application/json; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp

class StudioRevisionCompareExportView(StudioMixin, View):
    """CSV детального сравнения двух ревизий."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.audit import export_revision_compare_csv
        from delayu.services.studio_revision_compare import compare_snapshots_detailed

        rev_a = request.GET.get("a", "").strip()
        rev_b = request.GET.get("b", "").strip()
        if not rev_a or not rev_b:
            return JsonResponse({"ok": False, "error": "a and b required"}, status=400)

        def load_snapshot(token: str) -> dict:
            if token == "live":
                return studio_admin.capture_snapshot(m.subsystem)
            if token == "draft":
                return studio_admin.effective_snapshot(m.subsystem, include_draft=True)
            rev = get_object_or_404(
                StudioConfigRevision, pk=int(token), subsystem=m.subsystem
            )
            return rev.snapshot or {}

        try:
            before = load_snapshot(rev_a)
            after = load_snapshot(rev_b)
        except ValueError:
            return JsonResponse({"ok": False, "error": "invalid id"}, status=400)
        result = compare_snapshots_detailed(before, after)
        return export_revision_compare_csv(
            m.subsystem, result, rev_a=rev_a, rev_b=rev_b
        )

class StudioActivityDigestView(StudioMixin, View):
    """JSON-сводка активности Студии за период."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_activity import build_studio_activity_digest

        days = int(request.GET.get("days") or 7)
        limit = int(request.GET.get("limit") or 30)
        return JsonResponse(build_studio_activity_digest(m.subsystem, days=days, limit=limit))

class StudioActivityExportView(StudioMixin, View):
    """CSV активности Студии."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.audit import export_studio_activity_digest_csv

        days = int(request.GET.get("days") or 7)
        return export_studio_activity_digest_csv(m.subsystem, days=days)

class StudioActivityNotifyView(StudioMixin, View):
    """Отправить сводку активности администраторам подсистемы."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            payload = {}
        days = int(payload.get("days") or request.GET.get("days") or 7)
        from delayu.services.studio_activity import notify_studio_activity_digest_admins

        count = notify_studio_activity_digest_admins(m.subsystem, days=days)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.activity_digest",
            "Subsystem",
            m.subsystem.pk,
            payload={"days": days, "notified": count},
            request=request,
        )
        return JsonResponse({"ok": True, "notified": count, "days": days})

class StudioActivityScheduleApiView(StudioMixin, View):
    """Расписание автоматической рассылки сводки активности."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_activity_schedule import get_activity_digest_schedule

        sched = get_activity_digest_schedule(m.subsystem)
        return JsonResponse({"ok": True, "schedule": sched or {}})

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_activity_schedule import set_activity_digest_schedule

        sched = set_activity_digest_schedule(
            m.subsystem,
            enabled=payload.get("enabled", True),
            interval_days=int(payload.get("interval_days") or 7),
            digest_days=int(payload.get("digest_days") or 7),
        )
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.activity_digest_schedule",
            "Subsystem",
            m.subsystem.pk,
            payload=sched,
            request=request,
        )
        return JsonResponse({"ok": True, "schedule": sched})

class StudioRevisionsListApiView(StudioMixin, View):
    """JSON-список ревизий (закреплённые первыми)."""

    def get(self, request):
        m = _ctx_membership(self)
        limit = int(request.GET.get("limit") or 20)
        offset = int(request.GET.get("offset") or 0)
        tag = request.GET.get("tag", "").strip()
        q = request.GET.get("q", "").strip()
        return JsonResponse(
            studio_admin.list_studio_revisions(
                m.subsystem, limit=limit, offset=offset, tag=tag, q=q
            )
        )

class StudioRevisionTagsApiView(StudioMixin, View):
    """Список уникальных тегов ревизий."""

    def get(self, request):
        m = _ctx_membership(self)
        return JsonResponse(
            {"ok": True, "tags": studio_admin.list_revision_tags(m.subsystem)}
        )

class StudioRevisionsBulkExportView(StudioMixin, View):
    """ZIP-архив всех ревизий."""

    def get(self, request):
        m = _ctx_membership(self)
        max_revisions = int(request.GET.get("max") or 500)
        tag = request.GET.get("tag", "").strip()
        q = request.GET.get("q", "").strip()
        pinned_only = request.GET.get("pinned") == "1"
        resp = studio_admin.export_revisions_archive(
            m.subsystem,
            max_revisions=max_revisions,
            tag=tag,
            pinned_only=pinned_only,
            q=q,
        )
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.export_revisions",
            "Subsystem",
            m.subsystem.pk,
            payload={
                "max": max_revisions,
                "tag": tag or "",
                "q": q or "",
                "pinned_only": pinned_only,
            },
            request=request,
        )
        return resp

class StudioBlueprintCompareApiView(StudioMixin, View):
    """Сравнение шаблона конфигурации с ревизией."""

    def get(self, request):
        m = _ctx_membership(self)
        blueprint_id = request.GET.get("blueprint_id", "").strip()
        rev_id = request.GET.get("revision_id", "").strip()
        if not blueprint_id or not rev_id:
            return JsonResponse(
                {"ok": False, "error": "blueprint_id and revision_id required"},
                status=400,
            )
        try:
            result = studio_admin.compare_blueprint_with_revision(
                m.subsystem, blueprint_id, int(rev_id)
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.blueprint_compare",
            "StudioConfigRevision",
            rev_id,
            payload={"blueprint": blueprint_id, "revision_id": rev_id},
            request=request,
        )
        return JsonResponse(result)

class StudioBlueprintCompareLiveApiView(StudioMixin, View):
    """Сравнение шаблона с текущей опубликованной конфигурацией."""

    def get(self, request):
        m = _ctx_membership(self)
        blueprint_id = request.GET.get("blueprint_id", "").strip()
        if not blueprint_id:
            return JsonResponse({"ok": False, "error": "blueprint_id required"}, status=400)
        try:
            result = studio_admin.compare_blueprint_with_live(m.subsystem, blueprint_id)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.blueprint_compare_live",
            "Subsystem",
            m.subsystem.pk,
            payload={"blueprint": blueprint_id},
            request=request,
        )
        return JsonResponse(result)

class StudioBlueprintPackageCompareApiView(StudioMixin, View):
    """Сравнение JSON-шаблона с ревизией."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        rev_id = payload.get("revision_id")
        package = payload.get("package") or payload
        if not rev_id:
            return JsonResponse({"ok": False, "error": "revision_id required"}, status=400)
        try:
            result = studio_admin.compare_blueprint_package_with_revision(
                m.subsystem, package, int(rev_id)
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.blueprint_package_compare",
            "StudioConfigRevision",
            rev_id,
            payload={"revision_id": rev_id},
            request=request,
        )
        return JsonResponse(result)

class StudioBlueprintPackageCompareLiveApiView(StudioMixin, View):
    """Сравнение JSON-шаблона с текущей конфигурацией."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        package = payload.get("package") or payload
        try:
            result = studio_admin.compare_blueprint_package_with_live(m.subsystem, package)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.blueprint_package_compare_live",
            "Subsystem",
            m.subsystem.pk,
            payload={"blueprint": result.get("blueprint") or "custom"},
            request=request,
        )
        return JsonResponse(result)

class StudioRevisionPruneApiView(StudioMixin, View):
    """Очистка старых ревизий (с сохранением закреплённых)."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        keep = int(payload.get("keep") or 50)
        dry_run = payload.get("dry_run") is True
        result = studio_admin.prune_studio_revisions(m.subsystem, keep=keep, dry_run=dry_run)
        if result.get("ok") and not dry_run:
            audit.log_action(
                request.user,
                m.subsystem,
                "studio.prune_revisions",
                "Subsystem",
                m.subsystem.pk,
                payload={
                    "keep": keep,
                    "deleted": result.get("deleted"),
                    "remaining": result.get("remaining"),
                },
                request=request,
            )
            from delayu.services.studio_publish_events import on_studio_revisions_pruned

            on_studio_revisions_pruned(
                m.subsystem,
                request.user,
                keep=keep,
                deleted=result.get("deleted") or 0,
                remaining=result.get("remaining") or 0,
            )
        return JsonResponse(result)

class StudioRevisionPinApiView(StudioMixin, View):
    """Закрепить / открепить ревизию (не удаляется при prune)."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        rev_id = payload.get("revision_id")
        if not rev_id:
            return JsonResponse({"ok": False, "error": "revision_id required"}, status=400)
        rev = get_object_or_404(StudioConfigRevision, pk=int(rev_id), subsystem=m.subsystem)
        pinned = payload.get("pinned", True) is not False
        ids = studio_admin.set_revision_pinned(m.subsystem, rev.pk, pinned=pinned)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.pin_revision",
            "StudioConfigRevision",
            rev.pk,
            payload={"version": rev.version_label, "pinned": pinned},
            request=request,
        )
        return JsonResponse({"ok": True, "pinned": pinned, "pinned_ids": ids})

class StudioRevisionMetaApiView(StudioMixin, View):
    """Комментарий и теги ревизии."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        rev_id = payload.get("revision_id")
        if not rev_id:
            return JsonResponse({"ok": False, "error": "revision_id required"}, status=400)
        tags = payload.get("tags")
        if tags is not None and not isinstance(tags, list):
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            else:
                tags = []
        try:
            result = studio_admin.update_revision_meta(
                m.subsystem,
                int(rev_id),
                comment=payload.get("comment") if "comment" in payload else None,
                tags=tags if "tags" in payload else None,
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        rev = get_object_or_404(StudioConfigRevision, pk=int(rev_id), subsystem=m.subsystem)
        from delayu.services.studio_publish_events import on_studio_revision_meta_updated

        on_studio_revision_meta_updated(
            m.subsystem,
            request.user,
            rev,
            comment=result.get("comment") or "",
            tags=result.get("tags") or [],
        )
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.revision_meta",
            "StudioConfigRevision",
            rev_id,
            payload={
                "comment": result.get("comment"),
                "tags": result.get("tags"),
            },
            request=request,
        )
        return JsonResponse(result)

class StudioDefaultPublishTagsApiView(StudioMixin, View):
    """Теги по умолчанию при публикации."""

    def get(self, request):
        m = _ctx_membership(self)
        return JsonResponse(
            {
                "ok": True,
                "tags": studio_admin.get_default_publish_tags(m.subsystem),
                "pending": studio_admin.get_pending_publish_tags(m.subsystem),
            }
        )

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        tags = payload.get("tags")
        if tags is not None and not isinstance(tags, list):
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            else:
                tags = []
        saved = studio_admin.set_default_publish_tags(m.subsystem, tags or [])
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.default_publish_tags",
            "Subsystem",
            m.subsystem.pk,
            payload={"tags": saved},
            request=request,
        )
        return JsonResponse({"ok": True, "tags": saved})

class StudioClearPendingPublishTagsApiView(StudioMixin, View):
    """Сброс pending-тегов (после шаблона), без публикации."""

    def post(self, request):
        m = _ctx_membership(self)
        cleared = studio_admin.get_pending_publish_tags(m.subsystem)
        studio_admin.clear_pending_publish_tags(m.subsystem)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.pending_publish_tags_clear",
            "Subsystem",
            m.subsystem.pk,
            payload={"cleared": cleared},
            request=request,
        )
        return JsonResponse({"ok": True, "cleared": cleared, "pending": []})

class StudioRevisionBulkTagsApiView(StudioMixin, View):
    """Массовое изменение тегов ревизий."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        tags = payload.get("tags")
        if tags is not None and not isinstance(tags, list):
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            else:
                tags = []
        result = studio_admin.bulk_set_revision_tags(
            m.subsystem,
            payload.get("revision_ids") or [],
            tags or [],
            mode=(payload.get("mode") or "set"),
        )
        if result.get("count"):
            from delayu.services.studio_publish_events import on_studio_revision_tags_bulk

            on_studio_revision_tags_bulk(
                m.subsystem,
                request.user,
                revision_ids=result.get("updated") or [],
                mode=result.get("mode") or "set",
                tags=result.get("tags") or [],
                count=result.get("count") or 0,
            )
            audit.log_action(
                request.user,
                m.subsystem,
                "studio.revision_tags_bulk",
                "Subsystem",
                m.subsystem.pk,
                payload={
                    "mode": result.get("mode"),
                    "tags": result.get("tags"),
                    "count": result.get("count"),
                },
                request=request,
            )
        return JsonResponse(result)

class StudioComplianceScheduleApiView(StudioMixin, View):
    """Расписание автоматического compliance export."""

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_compliance_schedule import get_compliance_export_schedule

        sched = get_compliance_export_schedule(m.subsystem)
        return JsonResponse({"ok": True, "schedule": sched or {}})

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        from delayu.services.studio_compliance_schedule import set_compliance_export_schedule

        sched = set_compliance_export_schedule(
            m.subsystem,
            enabled=payload.get("enabled", True),
            interval_days=int(payload.get("interval_days") or 30),
            mask_pii=payload.get("mask_pii") is True,
            revision_tag=(payload.get("revision_tag") or "").strip(),
        )
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.compliance_export_schedule",
            "Subsystem",
            m.subsystem.pk,
            payload=sched,
            request=request,
        )
        return JsonResponse({"ok": True, "schedule": sched})

class StudioSchedulePublishDryRunApiView(StudioMixin, View):
    """Dry-run перед отложенной публикацией."""

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_publish_schedule import preview_schedule_publish
        from django.utils.dateparse import parse_datetime
        from django.utils import timezone as tz

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        at_raw = (payload.get("at") or "").strip()
        at = parse_datetime(at_raw)
        if at is None:
            return JsonResponse({"ok": False, "error": "Некорректная дата"}, status=400)
        if tz.is_naive(at):
            at = tz.make_aware(at, tz.get_current_timezone())
        schedule_tags = payload.get("tags")
        if schedule_tags is not None and not isinstance(schedule_tags, list):
            if isinstance(schedule_tags, str):
                schedule_tags = [t.strip() for t in schedule_tags.split(",") if t.strip()]
            else:
                schedule_tags = []
        try:
            result = preview_schedule_publish(
                m.subsystem,
                at,
                comment=payload.get("comment") or "",
                tags=schedule_tags,
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.dry_run.schedule",
            "Subsystem",
            m.subsystem.pk,
            payload={
                "at": at_raw,
                "changed_sections": (result.get("diff") or {}).get("changed_sections"),
                "publish_tags": result.get("publish_tags"),
            },
            request=request,
        )
        return JsonResponse(result)

class StudioRestoreRevisionApiView(StudioMixin, View):
    """Откат конфигурации к выбранной ревизии."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        rev_id = payload.get("revision_id")
        mode = payload.get("mode", "draft")
        if not rev_id:
            return JsonResponse({"ok": False, "error": "revision_id required"}, status=400)
        if mode not in ("draft", "apply"):
            return JsonResponse({"ok": False, "error": "invalid mode"}, status=400)
        from delayu.services.studio_import_risk import ImportRiskError

        rev = get_object_or_404(StudioConfigRevision, pk=int(rev_id), subsystem=m.subsystem)
        force = payload.get("force") is True
        try:
            result = studio_admin.restore_revision(
                m.subsystem, rev, request.user, mode=mode, force=force
            )
        except ImportRiskError as exc:
            return JsonResponse(
                {
                    "ok": False,
                    "error": str(exc),
                    "blocked": True,
                    "risk": exc.risk,
                },
                status=409,
            )
        m.subsystem.refresh_from_db()
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.restore",
            "StudioConfigRevision",
            rev.pk,
            payload={
                "mode": mode,
                "from": rev.version_label,
                "forced": force and bool(result.get("restore_risk", {}).get("blocked")),
            },
            request=request,
        )
        return JsonResponse({"ok": True, **result, "has_draft": m.subsystem.studio_has_draft})

class StudioRestoreDryRunApiView(StudioMixin, View):
    """Предпросмотр отката к ревизии без применения."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        rev_id = payload.get("revision_id")
        mode = payload.get("mode", "draft")
        if not rev_id:
            return JsonResponse({"ok": False, "error": "revision_id required"}, status=400)
        if mode not in ("draft", "apply"):
            return JsonResponse({"ok": False, "error": "invalid mode"}, status=400)
        rev = get_object_or_404(StudioConfigRevision, pk=int(rev_id), subsystem=m.subsystem)
        try:
            result = studio_admin.dry_run_restore(m.subsystem, rev, mode=mode)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.dry_run.restore",
            "StudioConfigRevision",
            rev.pk,
            payload={
                "mode": mode,
                "from": rev.version_label,
                "changed_sections": (result.get("diff") or {}).get("changed_sections"),
            },
            request=request,
        )
        return JsonResponse(result)

class StudioBlueprintApplyApiView(StudioMixin, View):
    """Применить шаблон конфигурации в черновик."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        blueprint_id = payload.get("blueprint_id")
        package = payload.get("blueprint") or payload
        role_map = payload.get("role_map") or {}
        try:
            if blueprint_id and not payload.get("blueprint"):
                result = studio_admin.apply_blueprint(
                    m.subsystem, blueprint_id, role_map=role_map
                )
            else:
                result = studio_admin.apply_blueprint_package(
                    m.subsystem, package, role_map=role_map
                )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc) or "unknown blueprint"}, status=400)
        m.subsystem.refresh_from_db()
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.blueprint",
            "Subsystem",
            m.subsystem.pk,
            payload=result,
            request=request,
        )
        return JsonResponse({"ok": True, **result, "has_draft": m.subsystem.studio_has_draft})

class StudioBlueprintPreviewApiView(StudioMixin, View):
    """Предпросмотр шаблона конфигурации без применения."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        blueprint_id = (payload.get("blueprint_id") or "").strip()
        if not blueprint_id:
            return JsonResponse({"ok": False, "error": "blueprint_id required"}, status=400)
        role_map = payload.get("role_map") or {}
        try:
            result = studio_admin.preview_blueprint(
                m.subsystem, blueprint_id, role_map=role_map
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        return JsonResponse(result)

class StudioPackageDiffApiView(StudioMixin, View):
    """Сравнение пакета/текущего состояния с ревизией."""

    def get(self, request):
        m = _ctx_membership(self)
        rev_pk = request.GET.get("revision_id")
        if not rev_pk:
            return JsonResponse({"ok": False, "error": "revision_id required"}, status=400)
        include_draft = request.GET.get("include_draft", "1") != "0"
        try:
            result = studio_admin.compare_with_revision(
                m.subsystem, int(rev_pk), include_draft=include_draft
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=404)
        return JsonResponse(result)

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        package = payload.get("package") or payload
        to_draft = payload.get("to_draft", True) is not False
        rev_pk = payload.get("revision_id")
        try:
            if rev_pk:
                rev = get_object_or_404(
                    StudioConfigRevision, pk=int(rev_pk), subsystem=m.subsystem
                )
                from delayu.services.studio_revision_compare import compare_snapshots_detailed

                incoming = package.get("snapshot") or package
                diff = compare_snapshots_detailed(rev.snapshot or {}, incoming)
                result = {
                    "ok": True,
                    "revision_label": rev.version_label,
                    "revision_id": rev.pk,
                    "diff": diff,
                    "entity_diffs": diff.get("entity_diffs") or {},
                    "policies_diff": diff.get("policies_diff") or {},
                    "has_detail_changes": diff.get("has_detail_changes"),
                }
            else:
                result = studio_admin.dry_run_import_package(
                    m.subsystem, package, to_draft=to_draft
                )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        if result.get("ok", True):
            audit.log_action(
                request.user,
                m.subsystem,
                "studio.dry_run.package",
                "Subsystem",
                m.subsystem.pk,
                payload={
                    "revision_id": rev_pk,
                    "changed_sections": (
                        (result.get("diff") or {}).get("changed_sections")
                        if isinstance(result.get("diff"), dict)
                        else None
                    ),
                    "stats": result.get("stats"),
                },
                request=request,
            )
        return JsonResponse(result)

class StudioBlueprintDryRunApiView(StudioMixin, View):
    """Dry-run шаблона конфигурации без применения."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        blueprint_id = (payload.get("blueprint_id") or "").strip()
        role_map = payload.get("role_map") or {}
        package = payload.get("package")
        try:
            if package:
                result = studio_admin.dry_run_blueprint_package(
                    m.subsystem, package, role_map=role_map
                )
            elif blueprint_id:
                result = studio_admin.dry_run_blueprint(
                    m.subsystem, blueprint_id, role_map=role_map
                )
            else:
                return JsonResponse({"ok": False, "error": "blueprint_id or package required"}, status=400)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.dry_run.blueprint",
            "Subsystem",
            m.subsystem.pk,
            payload={
                "blueprint": blueprint_id or (result.get("blueprint") if result else ""),
                "changed_sections": (result.get("diff") or {}).get("changed_sections"),
                "overwrites_draft": result.get("overwrites_draft"),
            },
            request=request,
        )
        return JsonResponse(result)

class StudioBlueprintExportApiView(StudioMixin, View):
    """Скачать шаблон конфигурации как JSON."""

    def get(self, request, blueprint_id):
        try:
            package = studio_admin.get_blueprint_package(blueprint_id)
        except ValueError:
            return JsonResponse({"ok": False, "error": "unknown blueprint"}, status=404)
        response = JsonResponse(package)
        response["Content-Disposition"] = (
            f'attachment; filename="blueprint-{blueprint_id}.json"'
        )
        return response

class StudioFormSchemaDiffApiView(StudioMixin, View):
    """Сравнение текущей схемы формы с опубликованной ревизией."""

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.form_schema_diff import compare_form_schemas

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        schema_id = payload.get("schema_id")
        current = payload.get("schema") or []
        if not schema_id:
            return JsonResponse({"ok": False, "error": "schema_id required"}, status=400)
        form = get_object_or_404(FormSchema, pk=int(schema_id), subsystem=m.subsystem)
        revision_id = payload.get("revision_id")
        rev_pk = int(revision_id) if revision_id else None
        baseline = studio_admin.baseline_form_schema(
            m.subsystem, form.code, revision_id=rev_pk
        )
        result = compare_form_schemas(baseline, current)
        result["form_code"] = form.code
        if rev_pk:
            rev = StudioConfigRevision.objects.filter(
                subsystem=m.subsystem, pk=rev_pk
            ).first()
            result["revision_label"] = rev.version_label if rev else str(rev_pk)
        else:
            rev = (
                StudioConfigRevision.objects.filter(subsystem=m.subsystem)
                .order_by("-created_at")
                .first()
            )
            result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioMenuDiffApiView(StudioMixin, View):
    """Сравнение текущего меню с ревизией."""

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_menu_layouts

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        layout = studio.normalize_menu_layout(payload.get("layout") or [])
        rev_pk = int(payload["revision_id"]) if payload.get("revision_id") else None
        baseline = studio_admin.baseline_menu_layout(m.subsystem, revision_id=rev_pk)
        result = compare_menu_layouts(baseline, layout)
        rev = studio_admin._revision_snapshot(m.subsystem, rev_pk)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioBpmDiffApiView(StudioMixin, View):
    """Сравнение текущего BPM-шаблона с ревизией."""

    module_code = "M33"

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_bpm_templates

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        template_id = payload.get("template_id")
        if not template_id:
            return JsonResponse({"ok": False, "error": "template_id required"}, status=400)
        tpl = get_object_or_404(BPMTemplate, pk=int(template_id), subsystem=m.subsystem)
        diagram = payload.get("diagram") or {}
        rev_pk = int(payload["revision_id"]) if payload.get("revision_id") else None
        baseline = studio_admin.baseline_bpm_template(
            m.subsystem, tpl.code, revision_id=rev_pk
        )
        result = compare_bpm_templates(baseline, diagram)
        result["template_code"] = tpl.code
        rev = studio_admin._revision_snapshot(m.subsystem, rev_pk)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioCorrespondenceDiffApiView(StudioMixin, View):
    """Сравнение маршрута СЭД с ревизией."""

    module_code = "M27"

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_correspondence_workflows

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        workflow = payload.get("workflow") or {}
        rev_pk = int(payload["revision_id"]) if payload.get("revision_id") else None
        baseline = studio_admin.baseline_correspondence_workflow(
            m.subsystem, revision_id=rev_pk
        )
        result = compare_correspondence_workflows(baseline, workflow)
        rev = studio_admin._revision_snapshot(m.subsystem, rev_pk)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioPoliciesDiffApiView(StudioMixin, View):
    """Сравнение политик с ревизией."""

    module_code = "M78"

    def get(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_policies

        rev_pk = request.GET.get("revision_id")
        rev_id = int(rev_pk) if rev_pk else None
        baseline = studio_admin.baseline_policies(m.subsystem, revision_id=rev_id)
        current = studio_admin.current_policies_snapshot(m.subsystem)
        compare_current = {
            "retention_years": current["retention_years"],
            "alert_days": current["alert_days"],
            "auto_purge": current["auto_purge"],
            "siem_enabled": current["siem_enabled"],
            "siem_webhook": current["siem_webhook"],
        }
        result = compare_policies(baseline, compare_current)
        rev = studio_admin._revision_snapshot(m.subsystem, rev_id)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioPrintDiffApiView(StudioMixin, View):
    """Сравнение печатной формы с ревизией."""

    module_code = "M29"

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_print_templates

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        template_id = payload.get("template_id")
        if not template_id:
            return JsonResponse({"ok": False, "error": "template_id required"}, status=400)
        tpl = get_object_or_404(PrintTemplate, pk=int(template_id), subsystem=m.subsystem)
        body = payload.get("body") or ""
        rev_pk = int(payload["revision_id"]) if payload.get("revision_id") else None
        baseline = studio_admin.baseline_print_template(
            m.subsystem, tpl.code, revision_id=rev_pk
        )
        result = compare_print_templates(baseline, body)
        result["template_code"] = tpl.code
        rev = studio_admin._revision_snapshot(m.subsystem, rev_pk)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioNsiDiffApiView(StudioMixin, View):
    """Сравнение справочника НСИ с ревизией."""

    module_code = "M73"

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_nsi_classifier

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        classifier_id = payload.get("classifier_id")
        if not classifier_id:
            return JsonResponse({"ok": False, "error": "classifier_id required"}, status=400)
        clf = get_object_or_404(NSIClassifier, pk=int(classifier_id), subsystem=m.subsystem)
        values = payload.get("values") or []
        rev_pk = int(payload["revision_id"]) if payload.get("revision_id") else None
        baseline = studio_admin.baseline_nsi_classifier(
            m.subsystem, clf.code, revision_id=rev_pk
        )
        result = compare_nsi_classifier(
            baseline,
            values,
            after_meta={
                "name": clf.name,
                "description": clf.description,
                "is_active": clf.is_active,
            },
        )
        result["classifier_code"] = clf.code
        rev = studio_admin._revision_snapshot(m.subsystem, rev_pk)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioIntegrationDiffApiView(StudioMixin, View):
    """Сравнение endpoint интеграции с ревизией."""

    module_code = "M42"

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.config_diff import compare_integration_endpoint

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        endpoint_id = payload.get("endpoint_id")
        if not endpoint_id:
            return JsonResponse({"ok": False, "error": "endpoint_id required"}, status=400)
        ep = get_object_or_404(IntegrationEndpoint, pk=int(endpoint_id), subsystem=m.subsystem)
        cfg = dict(ep.config or {})
        if isinstance(payload.get("pipeline"), dict):
            cfg["pipeline"] = payload["pipeline"]
        smev_cfg = payload.get("smev_config")
        if isinstance(smev_cfg, dict):
            for key in ("transport", "url", "test_mode", "client_id"):
                if key in smev_cfg:
                    cfg[key] = smev_cfg[key]
        rev_pk = int(payload["revision_id"]) if payload.get("revision_id") else None
        baseline = studio_admin.baseline_integration_endpoint(
            m.subsystem, ep.code, revision_id=rev_pk
        )
        result = compare_integration_endpoint(
            baseline,
            {
                "endpoint_type": ep.endpoint_type,
                "is_active": ep.is_active,
                "max_retries": ep.max_retries,
                "config": cfg,
            },
        )
        result["endpoint_code"] = ep.code
        rev = studio_admin._revision_snapshot(m.subsystem, rev_pk)
        result["revision_label"] = rev.version_label if rev else "—"
        return JsonResponse(result)

class StudioCloneConfigApiView(StudioMixin, View):
    """Клонирование конфигурации в другую подсистему."""

    def post(self, request):
        m = _ctx_membership(self)
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        target_code = (payload.get("target_code") or "").strip()
        if not target_code:
            return JsonResponse({"ok": False, "error": "target_code required"}, status=400)
        target_membership = (
            SubsystemMembership.objects.filter(
                user=request.user, subsystem__code=target_code
            )
            .select_related("subsystem")
            .first()
        )
        if not target_membership:
            return JsonResponse(
                {"ok": False, "error": "Нет доступа к целевой подсистеме"},
                status=403,
            )
        if not request.user.is_superuser:
            from delayu.models import ModuleCatalog
            from delayu.services.role_inheritance import role_has_action

            if not SubsystemModule.objects.filter(
                subsystem=target_membership.subsystem,
                module__code="M01",
                enabled=True,
            ).exists():
                return JsonResponse(
                    {"ok": False, "error": "Модуль M01 не включён в целевой подсистеме"},
                    status=403,
                )
            mod = ModuleCatalog.objects.filter(code="M01").first()
            if not mod or not role_has_action(target_membership.role, mod, "change"):
                return JsonResponse(
                    {"ok": False, "error": "Недостаточно прав в целевой подсистеме"},
                    status=403,
                )
        to_draft = payload.get("to_draft", True) is not False
        include_draft = payload.get("include_draft", False) is True
        try:
            result = studio_admin.clone_studio_config(
                m.subsystem,
                target_membership.subsystem,
                to_draft=to_draft,
                include_draft=include_draft,
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.clone_config",
            "Subsystem",
            target_membership.subsystem.pk,
            payload={
                "source": m.subsystem.code,
                "target": target_code,
                "to_draft": to_draft,
                "include_draft": include_draft,
                "stats": result.get("stats"),
            },
            request=request,
        )
        audit.log_action(
            request.user,
            target_membership.subsystem,
            "studio.clone_import",
            "Subsystem",
            m.subsystem.pk,
            payload={
                "source": m.subsystem.code,
                "target": target_code,
                "to_draft": to_draft,
                "include_draft": include_draft,
                "stats": result.get("stats"),
            },
            request=request,
        )
        return JsonResponse(result)

class StudioSchedulePublishApiView(StudioMixin, View):
    """Отложенная публикация черновика."""

    def post(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_publish_schedule import set_scheduled_publish
        from django.utils.dateparse import parse_datetime
        from django.utils import timezone as tz

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
        at_raw = (payload.get("at") or "").strip()
        at = parse_datetime(at_raw)
        if at is None:
            return JsonResponse({"ok": False, "error": "Некорректная дата"}, status=400)
        if tz.is_naive(at):
            at = tz.make_aware(at, tz.get_current_timezone())
        schedule_tags = payload.get("tags")
        if schedule_tags is not None and not isinstance(schedule_tags, list):
            if isinstance(schedule_tags, str):
                schedule_tags = [t.strip() for t in schedule_tags.split(",") if t.strip()]
            else:
                schedule_tags = []
        try:
            sched = set_scheduled_publish(
                m.subsystem,
                at,
                comment=payload.get("comment") or "",
                user_id=request.user.pk,
                tags=schedule_tags,
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        audit.log_action(
            request.user,
            m.subsystem,
            "studio.schedule_publish",
            payload={"at": at_raw, "tags": sched.get("tags") or []},
            request=request,
        )
        return JsonResponse({"ok": True, "scheduled": sched})

    def delete(self, request):
        m = _ctx_membership(self)
        from delayu.services.studio_publish_schedule import cancel_scheduled_publish

        cancelled = cancel_scheduled_publish(m.subsystem)
        if cancelled:
            audit.log_action(
                request.user,
                m.subsystem,
                "studio.cancel_schedule",
                request=request,
            )
        return JsonResponse({"ok": True, "cancelled": cancelled})

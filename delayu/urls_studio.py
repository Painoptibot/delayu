"""Маршруты студии конструкторов."""

from django.urls import path

from delayu import views_studio

urlpatterns = [
    path("studio/", views_studio.StudioHubView.as_view(), name="platform-studio"),
    path("studio/preview/", views_studio.StudioPreviewView.as_view(), name="platform-studio-preview"),
    path("studio/forms/", views_studio.StudioFormBuilderView.as_view(), name="platform-studio-forms"),
    path("studio/forms/<int:pk>/", views_studio.StudioFormBuilderView.as_view(), name="platform-studio-form-edit"),
    path("studio/bpm/", views_studio.StudioBpmEditorView.as_view(), name="platform-studio-bpm"),
    path("studio/bpm/<int:pk>/", views_studio.StudioBpmEditorView.as_view(), name="platform-studio-bpm-edit"),
    path("studio/menu/", views_studio.StudioMenuEditorView.as_view(), name="platform-studio-menu"),
    path("studio/dashboard/", views_studio.StudioDashboardEditorView.as_view(), name="platform-studio-dashboard"),
    path("studio/today/", views_studio.StudioTodayEditorView.as_view(), name="platform-studio-today"),
    path("studio/correspondence/", views_studio.StudioCorrespondenceEditorView.as_view(), name="platform-studio-correspondence"),
    path("studio/print/", views_studio.StudioPrintEditorView.as_view(), name="platform-studio-print"),
    path("studio/print/<int:pk>/", views_studio.StudioPrintEditorView.as_view(), name="platform-studio-print-edit"),
    path("studio/permissions/", views_studio.StudioPermissionsEditorView.as_view(), name="platform-studio-permissions"),
    path("studio/nsi/", views_studio.StudioNsiEditorView.as_view(), name="platform-studio-nsi"),
    path("studio/nsi/<int:pk>/", views_studio.StudioNsiEditorView.as_view(), name="platform-studio-nsi-edit"),
    path("studio/integration/", views_studio.StudioIntegrationEditorView.as_view(), name="platform-studio-integration"),
    path("studio/integration/<int:pk>/", views_studio.StudioIntegrationEditorView.as_view(), name="platform-studio-integration-edit"),
    path("studio/policies/", views_studio.StudioPoliciesEditorView.as_view(), name="platform-studio-policies"),
    path("studio/setup/", views_studio.StudioSetupWizardView.as_view(), name="platform-studio-setup"),
    path("studio/cabinet/", views_studio.StudioCabinetEditorView.as_view(), name="platform-studio-cabinet"),
    path("studio/api/<slug:editor>/save/", views_studio.StudioSaveApiView.as_view(), name="platform-studio-save"),
    path("studio/api/publish/", views_studio.StudioPublishApiView.as_view(), name="platform-studio-publish"),
    path(
        "studio/api/publish/default-tags/",
        views_studio.StudioDefaultPublishTagsApiView.as_view(),
        name="platform-studio-publish-default-tags",
    ),
    path(
        "studio/api/publish/pending-tags/clear/",
        views_studio.StudioClearPendingPublishTagsApiView.as_view(),
        name="platform-studio-clear-pending-tags",
    ),
    path(
        "studio/api/publish/dry-run/",
        views_studio.StudioPublishDryRunApiView.as_view(),
        name="platform-studio-publish-dry-run",
    ),
    path("studio/api/discard-draft/", views_studio.StudioDiscardDraftApiView.as_view(), name="platform-studio-discard-draft"),
    path("studio/api/bpm/simulate/", views_studio.StudioBpmSimulateApiView.as_view(), name="platform-studio-bpm-simulate"),
    path("studio/api/bpm/metrics/", views_studio.StudioBpmMetricsApiView.as_view(), name="platform-studio-bpm-metrics"),
    path("studio/api/export/", views_studio.StudioExportConfigView.as_view(), name="platform-studio-export"),
    path(
        "studio/api/audit/export.csv",
        views_studio.StudioAuditExportView.as_view(),
        name="platform-studio-audit-export",
    ),
    path(
        "studio/api/audit/forced/export.csv",
        views_studio.StudioForcedAuditExportView.as_view(),
        name="platform-studio-forced-audit-export",
    ),
    path(
        "studio/api/compliance/export.zip",
        views_studio.StudioComplianceExportView.as_view(),
        name="platform-studio-compliance-export",
    ),
    path(
        "studio/api/compliance/schedule/",
        views_studio.StudioComplianceScheduleApiView.as_view(),
        name="platform-studio-compliance-schedule",
    ),
    path("studio/api/import/", views_studio.StudioImportConfigApiView.as_view(), name="platform-studio-import"),
    path(
        "studio/api/revisions/compare/",
        views_studio.StudioRevisionCompareApiView.as_view(),
        name="platform-studio-revision-compare",
    ),
    path(
        "studio/api/revisions/compare/export.csv",
        views_studio.StudioRevisionCompareExportView.as_view(),
        name="platform-studio-revision-compare-export",
    ),
    path(
        "studio/api/revisions/<int:revision_id>/export/",
        views_studio.StudioRevisionExportView.as_view(),
        name="platform-studio-revision-export",
    ),
    path(
        "studio/api/summary/",
        views_studio.StudioSummaryApiView.as_view(),
        name="platform-studio-summary",
    ),
    path(
        "studio/api/activity/",
        views_studio.StudioActivityDigestView.as_view(),
        name="platform-studio-activity",
    ),
    path(
        "studio/api/activity/export.csv",
        views_studio.StudioActivityExportView.as_view(),
        name="platform-studio-activity-export",
    ),
    path(
        "studio/api/activity/notify/",
        views_studio.StudioActivityNotifyView.as_view(),
        name="platform-studio-activity-notify",
    ),
    path(
        "studio/api/activity/schedule/",
        views_studio.StudioActivityScheduleApiView.as_view(),
        name="platform-studio-activity-schedule",
    ),
    path(
        "studio/api/revisions/",
        views_studio.StudioRevisionsListApiView.as_view(),
        name="platform-studio-revisions-list",
    ),
    path(
        "studio/api/revisions/tags/",
        views_studio.StudioRevisionTagsApiView.as_view(),
        name="platform-studio-revision-tags",
    ),
    path(
        "studio/api/revisions/export.zip",
        views_studio.StudioRevisionsBulkExportView.as_view(),
        name="platform-studio-revisions-export",
    ),
    path(
        "studio/api/blueprints/compare/",
        views_studio.StudioBlueprintCompareApiView.as_view(),
        name="platform-studio-blueprint-compare",
    ),
    path(
        "studio/api/blueprints/compare/live/",
        views_studio.StudioBlueprintCompareLiveApiView.as_view(),
        name="platform-studio-blueprint-compare-live",
    ),
    path(
        "studio/api/blueprints/compare/package/",
        views_studio.StudioBlueprintPackageCompareApiView.as_view(),
        name="platform-studio-blueprint-package-compare",
    ),
    path(
        "studio/api/blueprints/compare/package/live/",
        views_studio.StudioBlueprintPackageCompareLiveApiView.as_view(),
        name="platform-studio-blueprint-package-compare-live",
    ),
    path(
        "studio/api/revisions/prune/",
        views_studio.StudioRevisionPruneApiView.as_view(),
        name="platform-studio-revision-prune",
    ),
    path(
        "studio/api/revisions/pin/",
        views_studio.StudioRevisionPinApiView.as_view(),
        name="platform-studio-revision-pin",
    ),
    path(
        "studio/api/revisions/meta/",
        views_studio.StudioRevisionMetaApiView.as_view(),
        name="platform-studio-revision-meta",
    ),
    path(
        "studio/api/revisions/tags/bulk/",
        views_studio.StudioRevisionBulkTagsApiView.as_view(),
        name="platform-studio-revision-bulk-tags",
    ),
    path(
        "studio/api/publish/schedule/dry-run/",
        views_studio.StudioSchedulePublishDryRunApiView.as_view(),
        name="platform-studio-schedule-dry-run",
    ),
    path(
        "studio/api/revisions/restore/",
        views_studio.StudioRestoreRevisionApiView.as_view(),
        name="platform-studio-revision-restore",
    ),
    path(
        "studio/api/revisions/restore/dry-run/",
        views_studio.StudioRestoreDryRunApiView.as_view(),
        name="platform-studio-revision-restore-dry-run",
    ),
    path(
        "studio/api/blueprints/apply/",
        views_studio.StudioBlueprintApplyApiView.as_view(),
        name="platform-studio-blueprint-apply",
    ),
    path(
        "studio/api/blueprints/preview/",
        views_studio.StudioBlueprintPreviewApiView.as_view(),
        name="platform-studio-blueprint-preview",
    ),
    path(
        "studio/api/blueprints/dry-run/",
        views_studio.StudioBlueprintDryRunApiView.as_view(),
        name="platform-studio-blueprint-dry-run",
    ),
    path(
        "studio/api/blueprints/validate/",
        views_studio.StudioBlueprintValidateApiView.as_view(),
        name="platform-studio-blueprint-validate",
    ),
    path(
        "studio/api/package/diff/",
        views_studio.StudioPackageDiffApiView.as_view(),
        name="platform-studio-package-diff",
    ),
    path(
        "studio/api/package/validate/",
        views_studio.StudioPackageValidateApiView.as_view(),
        name="platform-studio-package-validate",
    ),
    path(
        "studio/api/blueprints/<slug:blueprint_id>/export/",
        views_studio.StudioBlueprintExportApiView.as_view(),
        name="platform-studio-blueprint-export",
    ),
    path(
        "studio/api/forms/diff/",
        views_studio.StudioFormSchemaDiffApiView.as_view(),
        name="platform-studio-form-diff",
    ),
    path(
        "studio/api/menu/diff/",
        views_studio.StudioMenuDiffApiView.as_view(),
        name="platform-studio-menu-diff",
    ),
    path(
        "studio/api/bpm/diff/",
        views_studio.StudioBpmDiffApiView.as_view(),
        name="platform-studio-bpm-diff",
    ),
    path(
        "studio/api/correspondence/diff/",
        views_studio.StudioCorrespondenceDiffApiView.as_view(),
        name="platform-studio-correspondence-diff",
    ),
    path(
        "studio/api/policies/diff/",
        views_studio.StudioPoliciesDiffApiView.as_view(),
        name="platform-studio-policies-diff",
    ),
    path(
        "studio/api/print/diff/",
        views_studio.StudioPrintDiffApiView.as_view(),
        name="platform-studio-print-diff",
    ),
    path(
        "studio/api/nsi/diff/",
        views_studio.StudioNsiDiffApiView.as_view(),
        name="platform-studio-nsi-diff",
    ),
    path(
        "studio/api/integration/diff/",
        views_studio.StudioIntegrationDiffApiView.as_view(),
        name="platform-studio-integration-diff",
    ),
    path(
        "studio/api/clone/",
        views_studio.StudioCloneConfigApiView.as_view(),
        name="platform-studio-clone",
    ),
    path(
        "studio/api/schedule-publish/",
        views_studio.StudioSchedulePublishApiView.as_view(),
        name="platform-studio-schedule-publish",
    ),
    path(
        "studio/api/integration/dry-run/",
        views_studio.StudioIntegrationDryRunApiView.as_view(),
        name="platform-studio-integration-dry-run",
    ),
    path(
        "studio/api/integration/run/",
        views_studio.StudioIntegrationRunApiView.as_view(),
        name="platform-studio-integration-run",
    ),
    path(
        "studio/api/setup/",
        views_studio.StudioSetupApiView.as_view(),
        name="platform-studio-setup-api",
    ),
]

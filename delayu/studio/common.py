"""Студия ДелаЮ — визуальные конструкторы (drag-and-drop)."""
import json

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from delayu.mixins import ModulePermissionMixin
from delayu.models import (
    BPMTemplate,
    FormSchema,
    IntegrationEndpoint,
    NSIClassifier,
    NSIValue,
    PrintTemplate,
    Role,
    RoleStudioLayout,
    StudioConfigRevision,
    SubsystemMembership,
    SubsystemModule,
    UserDashboardLayout,
    UserProfile,
)
from delayu.services import audit, studio
from delayu.services import studio_admin
from delayu.services.access import user_can
from delayu.services.form_schemas import sync_registry_form_schema
from delayu.services.roles import (
    PERM_ACTIONS,
    build_matrix_rows,
    enabled_modules_for_subsystem,
    permissions_from_post,
    save_role_permissions,
)
from delayu.views_platform import _ctx_membership


STUDIO_EDITOR_SECTIONS = (
    ("workplace", "Рабочее место"),
    ("processes", "Меню и процессы"),
    ("access", "Права и данные"),
    ("delivery", "Поставка"),
)

STUDIO_EDITORS = [
    {"slug": "preview", "title": "Просмотр как роль", "module": "M01", "icon": "ri-eye-line", "section": "workplace"},
    {"slug": "dashboard", "title": "Дашборд руководителя", "module": "M85", "icon": "ri-bar-chart-line", "section": "workplace"},
    {"slug": "today", "title": "Мне на сегодня", "module": "M08", "icon": "ri-calendar-check-line", "section": "workplace"},
    {"slug": "cabinet", "title": "Личный кабинет", "module": "M07", "icon": "ri-user-settings-line", "section": "workplace"},
    {"slug": "menu", "title": "Меню подсистемы", "module": "M01", "icon": "ri-menu-line", "section": "processes"},
    {"slug": "forms", "title": "Карточка дела / формы", "module": "M74", "icon": "ri-layout-4-line", "section": "processes"},
    {"slug": "bpm", "title": "BPMN-процессы", "module": "M33", "icon": "ri-flow-chart", "section": "processes"},
    {"slug": "correspondence", "title": "Маршрут СЭД", "module": "M27", "icon": "ri-mail-send-line", "section": "processes"},
    {"slug": "permissions", "title": "Матрица прав", "module": "M02", "icon": "ri-shield-user-line", "section": "access"},
    {"slug": "nsi", "title": "Справочники НСИ", "module": "M73", "icon": "ri-list-check", "section": "access"},
    {"slug": "policies", "title": "Политики хранения", "module": "M78", "icon": "ri-archive-line", "section": "access"},
    {"slug": "print", "title": "Печатные формы", "module": "M29", "icon": "ri-printer-line", "section": "delivery"},
    {"slug": "integration", "title": "Pipeline интеграций", "module": "M42", "icon": "ri-plug-line", "section": "delivery"},
]


STUDIO_URLS = {
    "preview": "platform-studio-preview",
    "forms": "platform-studio-forms",
    "bpm": "platform-studio-bpm",
    "menu": "platform-studio-menu",
    "dashboard": "platform-studio-dashboard",
    "today": "platform-studio-today",
    "correspondence": "platform-studio-correspondence",
    "print": "platform-studio-print",
    "permissions": "platform-studio-permissions",
    "nsi": "platform-studio-nsi",
    "integration": "platform-studio-integration",
    "policies": "platform-studio-policies",
    "cabinet": "platform-studio-cabinet",
}


class StudioMixin(ModulePermissionMixin):
    module_code = "M01"
    required_action = "change"
    studio_slug = ""

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        editors = [{**e, "url": reverse(STUDIO_URLS[e["slug"]])} for e in STUDIO_EDITORS]
        ctx["studio_editors"] = editors
        ctx["studio_editor_groups"] = [
            {
                "title": title,
                "editors": [editor for editor in editors if editor["section"] == key],
            }
            for key, title in STUDIO_EDITOR_SECTIONS
        ]
        ctx["studio_active"] = self.studio_slug
        ctx["breadcrumbs"] = [
            {"label": "Студия ДелаЮ", "url": reverse("platform-studio")},
            {"label": next((e["title"] for e in STUDIO_EDITORS if e["slug"] == self.studio_slug), ""), "url": None},
        ]
        return ctx


STUDIO_AUDIT_ACTIONS = [
    ("", "Все действия Студии"),
    ("studio.publish", "Публикация"),
    ("studio.import", "Импорт пакета"),
    ("studio.restore", "Откат ревизии"),
    ("studio.clone_config", "Клонирование (источник)"),
    ("studio.clone_import", "Клонирование (цель)"),
    ("studio.blueprint", "Шаблон"),
    ("studio.dry_run.package", "Dry-run пакета"),
    ("studio.dry_run.blueprint", "Dry-run шаблона"),
    ("studio.dry_run.publish", "Dry-run публикации"),
    ("studio.dry_run.restore", "Dry-run отката"),
    ("studio.dry_run.schedule", "Dry-run планирования"),
    ("studio.compare_revisions", "Сравнение ревизий"),
    ("studio.blueprint_compare", "Шаблон vs ревизия"),
    ("studio.export_revision", "Экспорт ревизии"),
    ("studio.prune_revisions", "Очистка ревизий"),
    ("studio.pin_revision", "Закрепление ревизии"),
    ("studio.revision_meta", "Метаданные ревизии"),
    ("studio.export_revisions", "Экспорт всех ревизий"),
    ("studio.activity_digest", "Сводка активности (увед.)"),
    ("studio.schedule_publish", "Планирование публикации"),
    ("studio.forced_import", "Принудительный импорт (увед.)"),
    ("studio.scheduled_publish_done", "Публикация по расписанию"),
]

__all__ = [name for name in globals() if not name.startswith("__")]


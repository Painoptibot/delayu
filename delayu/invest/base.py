"""Общие права и помощники экранов инвестконтура."""

import os
from django.contrib import messages
from django.contrib.auth.mixins import AccessMixin
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.urls import reverse
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from delayu.forms_invest import InvestProjectForm
from delayu.models import Subsystem, UserProfile
from delayu.models_invest import InvestImportBatch, InvestProjectSite, InvestStopFactor
from delayu.services.access import get_membership_or_403, user_can
from delayu.services.invest_flags import ensure_automation_config
from delayu.services.odysseus_invest import get_invest_odysseus_open_url
from delayu.services.scope import is_platform_admin

PROJECT_WIZARD_SESSION_KEY = "invest_project_wizard"

ROLE_HOMES = {
    "invest_agency": {
        "title": "Агентство развития",
        "blurb": "Фокус на привлечении инвесторов, квалификации лидов и подготовке передачи в сопровождение.",
        "widgets": [
            {"label": "Новые лиды", "metric": "attraction"},
            {"label": "Передачи", "url_name": "invest-handoffs"},
            {"label": "Площадки", "url_name": "invest-sites"},
        ],
    },
    "invest_dept": {
        "title": "Департамент инвестиций",
        "blurb": "Контроль воронки, SLA, пакетов передачи и узких мест по муниципалитетам.",
        "widgets": [
            {"label": "Дашборд", "url_name": "invest-dashboard"},
            {"label": "Канбан", "url_name": "invest-kanban"},
            {"label": "Просрочки", "url_name": "invest-inbox"},
        ],
    },
    "invest_mo": {
        "title": "Муниципальный кабинет",
        "blurb": "Работа с проектами и площадками своего МО, актуализация сведений и ответы на запросы.",
        "widgets": [
            {"label": "Мои проекты", "metric": "projects_total"},
            {"label": "Площадки МО", "url_name": "invest-sites"},
            {"label": "Сегодня", "url_name": "invest-inbox"},
        ],
    },
    "invest_admin": {
        "title": "Администрирование инвестконтура",
        "blurb": "Настройка интеграций, автоматизации и сквозного контроля инвестконтура.",
        "widgets": [
            {"label": "Автоматизация", "url_name": "invest-automation"},
            {"label": "Интеграции", "url_name": "platform-integrations"},
            {"label": "Дашборд", "url_name": "invest-dashboard"},
        ],
    },
}

def _role_home_for_membership(membership):
    role_code = membership.role.code
    home = dict(ROLE_HOMES.get(role_code) or ROLE_HOMES["invest_agency"])
    role_homes = (ensure_automation_config(membership.subsystem).options or {}).get("role_homes") or {}
    override = role_homes.get(role_code) or {}
    for key in ("title", "blurb"):
        value = (override.get(key) or "").strip()
        if value:
            home[key] = value
    home["role_code"] = role_code
    return home

INVEST_ONBOARDING_STEPS = [
    {"id": "hub", "title": "Откройте обзор инвестконтура", "url_name": "invest-hub"},
    {"id": "inbox", "title": "Проверьте inbox Сегодня", "url_name": "invest-inbox"},
    {"id": "project_list", "title": "Откройте реестр проектов", "url_name": "invest-projects"},
    {"id": "project_detail", "title": "Изучите карточку проекта", "url_name": "invest-projects"},
    {"id": "dashboard", "title": "Посмотрите дашборд", "url_name": "invest-dashboard"},
    {"id": "kanban", "title": "Проверьте канбан", "url_name": "invest-kanban"},
    {"id": "sites", "title": "Откройте каталог площадок", "url_name": "invest-sites"},
    {"id": "handoffs", "title": "Проверьте передачи", "url_name": "invest-handoffs"},
    {"id": "automation", "title": "Проверьте автоматизацию", "url_name": "invest-automation"},
    {"id": "comments", "title": "Оставьте рабочий комментарий", "url_name": "invest-projects"},
]

def _invest_onboarding_state(user):
    profile, _ = UserProfile.objects.get_or_create(user=user, defaults={"is_platform_admin": False})
    state = dict(profile.onboarding_state or {})
    invest = dict(state.get("invest") or {})
    invest.setdefault("completed", [])
    return profile, state, invest

class InvestSubsystemMixin(AccessMixin):
    module_code = "I01"
    page_title = "Инвестконтур"

    def get_membership(self):
        if not hasattr(self, "_invest_membership"):
            self._invest_membership = get_membership_or_403(self.request)
        return self._invest_membership

    def get_subsystem(self):
        return self.get_membership().subsystem

    def dispatch(self, request, *args, **kwargs):
        # До ModulePermissionMixin: иначе AnonymousUser уходит в filter(user=…).
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        membership = get_membership_or_403(request)
        if (
            membership.subsystem.industry_template != "invest"
            or membership.subsystem.status != Subsystem.Status.ACTIVE
        ):
            messages.error(request, "Раздел доступен только в активном инвестконтуре. Переключите контур.")
            return redirect("platform-home")
        self._invest_membership = membership
        return super().dispatch(request, *args, **kwargs)

class InvestForbiddenResponseMixin:
    def dispatch(self, request, *args, **kwargs):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not user_can(
            request.user, self.module_code, self.required_action
        ):
            return HttpResponseForbidden(f"Нет доступа к {self.module_code}")
        return super().dispatch(request, *args, **kwargs)

class InvestImportRoleMixin:
    allowed_role_codes = {"invest_mo", "invest_dept", "invest_admin"}

    def dispatch(self, request, *args, **kwargs):
        membership = get_membership_or_403(request)
        if membership.role.code not in self.allowed_role_codes:
            return HttpResponseForbidden("Импорт доступен только ролям МО, департамента и администратора")
        return super().dispatch(request, *args, **kwargs)

def _import_batches_for_membership(membership):
    qs = InvestImportBatch.objects.filter(subsystem=membership.subsystem).select_related("organization")
    if membership.role.code == "invest_mo":
        qs = qs.filter(organization=membership.organization)
    return qs

def _membership_has_role(membership, allowed_role_codes):
    return membership.role.code in allowed_role_codes

def _forbidden_with_message(request, message):
    messages.error(request, message)
    return HttpResponseForbidden(message)

def _with_odysseus_cta(request, ctx, *, membership, project=None, site=None):
    ctx["odysseus_cta_url"] = get_invest_odysseus_open_url(
        request,
        membership=membership,
        project=project,
        site=site,
    )
    return ctx

def _stage_to_funnel() -> dict[str, str]:
    result = {}
    for funnel, transitions in InvestProjectForm.STAGE_TRANSITIONS.items():
        for stage, allowed in transitions.items():
            result[stage] = funnel
            for next_stage in allowed:
                result[next_stage] = funnel
    return result

def _can_bulk_update_stage(user, membership) -> bool:
    return (
        getattr(user, "is_superuser", False)
        or is_platform_admin(user)
        or membership.role.code in {"invest_admin", "invest_dept"}
    )

def _can_admin_override(user, membership) -> bool:
    return (
        getattr(user, "is_superuser", False)
        or is_platform_admin(user)
        or membership.role.code in {"invest_admin", "invest_dept"}
    )

def _completeness_actions(project, blockers):
    labels = {
        "name": "Добавьте наименование проекта",
        "investor_name": "Добавьте инвестора",
        "organization_id": "Укажите МО / территорию",
        "industry": "Добавьте отрасль",
        "package_incomplete": "Заполните обязательные пункты пакета",
        "mo_pending": "Закройте открытые задачи МО",
        "stop_factor": "Устраните открытые стоп-факторы",
    }
    actions = [labels.get(blocker, blocker) for blocker in blockers]
    if not project.contact_person:
        actions.append("Добавьте контактное лицо")
    if not project.contact_phone:
        actions.append("Добавьте телефон контакта")
    if not project.description:
        actions.append("Добавьте описание проекта")
    if project.investment_amount is None:
        actions.append("Укажите объём инвестиций")
    return list(dict.fromkeys(actions))

def _open_stop_factors(project):
    return project.stop_factors.filter(
        status__in=(InvestStopFactor.Status.OPEN, InvestStopFactor.Status.BLOCKING),
    )

def _passport_pdf_fonts():
    regular_name = "Helvetica"
    bold_name = "Helvetica-Bold"
    candidates = [
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for regular_path, bold_path in candidates:
        if os.path.exists(regular_path) and os.path.exists(bold_path):
            if "DelayuPassport" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("DelayuPassport", regular_path))
            if "DelayuPassportBold" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("DelayuPassportBold", bold_path))
            regular_name = "DelayuPassport"
            bold_name = "DelayuPassportBold"
            break
    return regular_name, bold_name

def _opendata_snapshot_from_entity(entity) -> dict | None:
    if entity is None:
        return None
    if hasattr(entity, "extras"):
        data = (entity.extras or {}).get("opendata")
        if isinstance(data, dict):
            return data
    if hasattr(entity, "external_ids"):
        data = (entity.external_ids or {}).get("opendata")
        if isinstance(data, dict):
            return data
    return None

def _with_opendata_context(ctx, *, entity, verify_url: str, can_verify: bool):
    ctx["opendata_snapshot"] = _opendata_snapshot_from_entity(entity)
    ctx["opendata_verify_url"] = verify_url
    ctx["opendata_can_verify"] = can_verify
    return ctx

def _coordinates_for_site(site):
    if site.latitude is not None and site.longitude is not None:
        return str(site.latitude), str(site.longitude)
    external = site.external_ids or {}
    coordinates = external.get("coordinates") or external.get("coords")
    if isinstance(coordinates, dict):
        lat = coordinates.get("lat") or coordinates.get("latitude")
        lon = coordinates.get("lon") or coordinates.get("lng") or coordinates.get("longitude")
        if lat and lon:
            return str(lat), str(lon)
    if isinstance(coordinates, (list, tuple)) and len(coordinates) >= 2:
        return str(coordinates[0]), str(coordinates[1])
    if isinstance(coordinates, str) and "," in coordinates:
        lat, lon = coordinates.split(",", 1)
        return lat.strip(), lon.strip()
    return None, None

def _restriction_zone_name(zone):
    if isinstance(zone, dict):
        return str(zone.get("name") or "").strip()
    return str(zone or "").strip()

def _restriction_zone_coords(zone):
    if not isinstance(zone, dict):
        return None
    coords = zone.get("coords")
    if not isinstance(coords, list) or len(coords) < 3:
        return None
    normalized = []
    for pair in coords:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            return None
        try:
            normalized.append([float(pair[0]), float(pair[1])])
        except (TypeError, ValueError):
            return None
    return normalized

def _restriction_zones_for_map(site):
    zones = []
    for zone in site.restriction_zones or []:
        name = _restriction_zone_name(zone)
        if not name:
            continue
        entry = {"name": name}
        coords = _restriction_zone_coords(zone)
        if coords:
            entry["coords"] = coords
        zones.append(entry)
    return zones

def _booking_badge_for_site(site):
    info = _booking_info_for_site(site)
    return info.get("badge") or ""

def _booking_info_for_site(site):
    links = list(getattr(site, "prefetched_project_links", None) or [])
    if not links:
        links = list(site.project_links.all())
    if not links:
        return {}
    priority = {
        InvestProjectSite.Role.SELECTED: 0,
        InvestProjectSite.Role.BOOKED: 1,
        InvestProjectSite.Role.PROPOSED: 2,
        InvestProjectSite.Role.CANDIDATE: 3,
    }
    link = sorted(links, key=lambda item: priority.get(item.role, 99))[0]
    project = getattr(link, "project", None)
    return {
        "badge": InvestProjectSite.Role(link.role).label,
        "projectName": getattr(project, "name", "") or "",
        "projectCode": getattr(project, "code", "") or "",
        "projectUrl": reverse("invest-project-detail", args=[project.pk]) if project else "",
    }

def _smev_payload_summary(payload):
    if not payload:
        return "—"
    keys = ("source", "area_ha", "vri", "land_category", "right_type", "received_at")
    parts = [f"{key}: {payload[key]}" for key in keys if payload.get(key)]
    if parts:
        return "; ".join(parts)
    return "; ".join(f"{key}: {value}" for key, value in list(payload.items())[:4])

def _smev_field_diff(payload):
    diff = (payload or {}).get("field_diff") or {}
    return [
        {"field": field, "old": values.get("old") or "—", "new": values.get("new") or "—"}
        for field, values in diff.items()
        if isinstance(values, dict)
    ]

def _campaign_progress(sites):
    campaigns = {}
    for site in sites:
        refresh = (site.external_ids or {}).get("mo_refresh") or {}
        campaign_id = refresh.get("campaign_id")
        if not campaign_id:
            continue
        campaign = campaigns.setdefault(
            campaign_id,
            {
                "campaign_id": campaign_id,
                "organization": site.organization,
                "requested_at": refresh.get("requested_at", ""),
                "counts": {},
                "total": 0,
            },
        )
        status = refresh.get("status") or "queued"
        campaign["counts"][status] = campaign["counts"].get(status, 0) + 1
        campaign["total"] += 1
    return sorted(campaigns.values(), key=lambda row: row["requested_at"], reverse=True)

__all__ = [
    'PROJECT_WIZARD_SESSION_KEY',
    'ROLE_HOMES',
    '_role_home_for_membership',
    'INVEST_ONBOARDING_STEPS',
    '_invest_onboarding_state',
    'InvestSubsystemMixin',
    'InvestForbiddenResponseMixin',
    'InvestImportRoleMixin',
    '_import_batches_for_membership',
    '_membership_has_role',
    '_forbidden_with_message',
    '_with_odysseus_cta',
    '_stage_to_funnel',
    '_can_bulk_update_stage',
    '_can_admin_override',
    '_completeness_actions',
    '_open_stop_factors',
    '_passport_pdf_fonts',
    '_opendata_snapshot_from_entity',
    '_with_opendata_context',
    '_coordinates_for_site',
    '_restriction_zone_name',
    '_restriction_zone_coords',
    '_restriction_zones_for_map',
    '_booking_badge_for_site',
    '_booking_info_for_site',
    '_smev_payload_summary',
    '_smev_field_diff',
    '_campaign_progress',
]

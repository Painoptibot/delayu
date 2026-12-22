"""Матрица ролей АИС УЖВ по ТЗ (п. 187–210)."""
from delayu.services.scope import UZHV_MODULE_CODES

UZHV_ADMIN_DENY = {"M42", "M43", "M44", "M45", "M67", "M68", "M69", "M70", "M71", "M72", "M83", "M86"}

# Коды, по которым собрано меню контура. Платформенные разделы (канбан, документы, BPM) сюда не входят.
CONTOUR_MENU_CODES = (
    "M22",
    "U01",
    "M24",
    "U02",
    "M15",
    "M16",
    "U03",
    "U04",
    "U05",
)

# Пустые коды меню: эти пункты видны всем, пока их явно не убрать.
PLATFORM_SHELL_URLS = frozenset(
    {"platform-home", "platform-help-center", "platform-onboarding-checklist"}
)

# Префиксы адресов одного отдела. Нет записи — роль видит весь контур УЖВ.
DEPARTMENT_PREFIXES: dict[str, tuple[str, ...]] = {
    "uzhv_queue_spec": (
        "uzhv-hub",
        "uzhv-create-hub",
        "uzhv-create-chain",
        "uzhv-deadlines",
        "uzhv-cases",
        "uzhv-case-",
        "uzhv-queue-",
        "uzhv-young-famil",
        "uzhv-citizen",
        "uzhv-lookup",
        "uzhv-interagency",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    # Малоимущие, очередь, молодые семьи и дети-сироты — одна роль.
    "uzhv_social_spec": (
        "uzhv-hub",
        "uzhv-create-hub",
        "uzhv-create-chain",
        "uzhv-deadlines",
        "uzhv-cases",
        "uzhv-case-",
        "uzhv-queue-",
        "uzhv-young-famil",
        "uzhv-orphan",
        "uzhv-citizen",
        "uzhv-lookup",
        "uzhv-interagency",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_specialist": (
        "uzhv-hub",
        "uzhv-create-hub",
        "uzhv-create-chain",
        "uzhv-deadlines",
        "uzhv-cases",
        "uzhv-case-",
        "uzhv-queue-",
        "uzhv-young-famil",
        "uzhv-citizen",
        "uzhv-lookup",
        "uzhv-interagency",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_orphan_spec": (
        "uzhv-orphan",
        "uzhv-lookup",
        "uzhv-citizen",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_contract_spec": (
        "uzhv-contract",
        "uzhv-lookup",
        "uzhv-privatization",
        "uzhv-personal-account",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_fund_spec": (
        "uzhv-fund",
        "uzhv-lookup",
        "uzhv-building",
        "uzhv-premise",
        "uzhv-personal-account",
        "uzhv-private-premise",
        "uzhv-resettlement",
        "uzhv-reconstruction",
        "uzhv-unfit",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_inspector": (
        "uzhv-lookup",
        "uzhv-inspection",
        "uzhv-prescription",
        "uzhv-admin-protocol",
        "uzhv-court-case",
        "uzhv-enforcement",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_appeals_spec": (
        "uzhv-appeal",
        "uzhv-lookup",
        "uzhv-deadlines",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    "uzhv_report_spec": (
        "uzhv-report",
        "uzhv-support",
        "uzhv-document",
    ),
    # Контур 4 письма УЖВ: найм и муниципальный фонд, без расселения и аварийных домов.
    "uzhv_hire_spec": (
        "uzhv-contract",
        "uzhv-lookup",
        "uzhv-privatization",
        "uzhv-fund",
        "uzhv-building",
        "uzhv-premise",
        "uzhv-personal-account",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    # Модуль 6: переселение из аварийного жилья.
    "uzhv_resettle_spec": (
        "uzhv-fund",
        "uzhv-lookup",
        "uzhv-building",
        "uzhv-premise",
        "uzhv-resettlement",
        "uzhv-unfit",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    # Модули 4 и 7: найм с муниципальным фондом и переселение из аварийного жилья.
    "uzhv_hire_resettle_spec": (
        "uzhv-contract",
        "uzhv-lookup",
        "uzhv-privatization",
        "uzhv-fund",
        "uzhv-building",
        "uzhv-premise",
        "uzhv-personal-account",
        "uzhv-resettlement",
        "uzhv-unfit",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
    # Контур 8: обращения и отчётность.
    "uzhv_office_spec": (
        "uzhv-appeal",
        "uzhv-lookup",
        "uzhv-deadlines",
        "uzhv-report",
        "uzhv-support",
        "uzhv-document",
        "uzhv-qr",
        "uzhv-bulk",
    ),
}

# (can_view, can_create, can_change, can_delete) — None = как can_view для create/change
ROLE_SPECS: dict[str, dict] = {
    "uzhv_admin": {"label": "Администратор", "system": True, "all_modules": True, "deny": UZHV_ADMIN_DENY},
    "uzhv_head": {
        "label": "Начальник УЖВ",
        "system": True,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M15", "M16", "M22", "M24", "M28", "U01", "U02", "U03"),
        "change": ("M15", "M16", "M22", "M24", "M28", "M73", "U01", "U02", "U03"),
        "delete": (),
    },
    "uzhv_deputy": {
        "label": "Заместитель начальника",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": True,
        "change": True,
        "delete": ("M02", "M03"),
    },
    "uzhv_queue_spec": {
        "label": "Специалист по учёту",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "M73", "M74", "U01"),
        "change": ("M22", "M73", "M74", "U01"),
        "delete": (),
    },
    "uzhv_social_spec": {
        "label": "Учёт, молодые семьи и дети-сироты",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "M73", "M74", "U01"),
        "change": ("M22", "M73", "M74", "U01"),
        "delete": (),
    },
    "uzhv_orphan_spec": {
        "label": "Специалист (дети-сироты)",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "U01"),
        "change": ("M22", "U01"),
        "delete": (),
    },
    "uzhv_contract_spec": {
        "label": "Специалист по договорам",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "U01"),
        "change": ("M22", "U01"),
        "delete": (),
    },
    "uzhv_fund_spec": {
        "label": "Специалист по жилфонду",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "U01"),
        "change": ("M22", "U01"),
        "delete": (),
    },
    "uzhv_inspector": {
        "label": "Инспектор (жилконтроль)",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "M24", "U01", "U02"),
        "change": ("M22", "M24", "U01", "U02"),
        "delete": (),
    },
    "uzhv_appeals_spec": {
        "label": "Специалист по обращениям",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M24", "M25", "U02"),
        "change": ("M24", "M25", "U02"),
        "delete": (),
    },
    "uzhv_report_spec": {
        "label": "Специалист отчётности",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M15", "M16", "U03"),
        "change": ("M15", "M16", "U03"),
        "delete": (),
    },
    "uzhv_hire_spec": {
        "label": "Специалист по найму и жилфонду",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "U01"),
        "change": ("M22", "U01"),
        "delete": (),
    },
    "uzhv_resettle_spec": {
        "label": "Специалист по переселению",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "U01"),
        "change": ("M22", "U01"),
        "delete": (),
    },
    "uzhv_hire_resettle_spec": {
        "label": "Найм, жилфонд и переселение",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "U01"),
        "change": ("M22", "U01"),
        "delete": (),
    },
    "uzhv_office_spec": {
        "label": "Специалист по обращениям и отчётности",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M15", "M16", "M24", "M25", "U02", "U03"),
        "change": ("M15", "M16", "M24", "M25", "U02", "U03"),
        "delete": (),
    },
    "uzhv_viewer": {
        "label": "Наблюдатель",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": (),
        "change": (),
        "delete": (),
    },
    # обратная совместимость с демо-учётками
    "uzhv_manager": {
        "label": "Руководитель УЖВ",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": True,
        "change": True,
        "delete": ("M02", "M03"),
    },
    "uzhv_specialist": {
        "label": "Специалист УЖВ",
        "system": False,
        "modules": CONTOUR_MENU_CODES,
        "create": ("M22", "M24", "M73", "M74", "U01", "U02"),
        "change": ("M22", "M24", "M73", "M74", "U01", "U02"),
        "delete": (),
    },
}


SUPPORT_STAFF_ROLES = frozenset(
    {"uzhv_admin", "uzhv_head", "uzhv_deputy", "uzhv_manager"}
)

# Эти роли заключают договоры найма. Приватизацию они ведут в журнале заявлений,
# поэтому в списке «Вид договора» на форме нового договора пункта нет.
CONTRACT_FORM_HIDES_PRIVATIZATION = frozenset({
    "uzhv_contract_spec",
    "uzhv_hire_spec",
    "uzhv_hire_resettle_spec",
})

_HIDE_READY = False


def ensure_hide_privatization_column():
    """Колонка роли: скрывать приватизацию в реестре договоров. Старые роли найма получают её сразу."""
    global _HIDE_READY
    if _HIDE_READY:
        return
    from django.db import connection
    from django.db.utils import OperationalError, ProgrammingError

    from delayu.models import Role

    table = Role._meta.db_table
    try:
        with connection.cursor() as cursor:
            present = {
                column.name
                for column in connection.introspection.get_table_description(cursor, table)
            }
            if "hide_privatization_contracts" not in present:
                cursor.execute(
                    f'ALTER TABLE "{table}" ADD COLUMN hide_privatization_contracts '
                    "boolean NOT NULL DEFAULT false"
                )
                cursor.execute(
                    f'UPDATE "{table}" SET hide_privatization_contracts = true WHERE code = ANY(%s)',
                    [list(CONTRACT_FORM_HIDES_PRIVATIZATION)],
                )
    except (OperationalError, ProgrammingError):
        return
    _HIDE_READY = True


def role_hides_privatization(role) -> bool:
    ensure_hide_privatization_column()
    if role is None:
        return False
    return bool(getattr(role, "hide_privatization_contracts", False))


def department_prefixes(role_code: str) -> tuple[str, ...] | None:
    """None — роль видит все разделы контура. Кортеж — только свой отдел."""
    return DEPARTMENT_PREFIXES.get(role_code)


DEPARTMENT_HOME = {
    "uzhv_queue_spec": "uzhv-cases",
    "uzhv_social_spec": "uzhv-cases",
    "uzhv_specialist": "uzhv-cases",
    "uzhv_orphan_spec": "uzhv-orphans",
    "uzhv_contract_spec": "uzhv-contracts",
    "uzhv_fund_spec": "uzhv-fund",
    "uzhv_inspector": "uzhv-inspections",
    "uzhv_appeals_spec": "uzhv-appeals",
    "uzhv_report_spec": "uzhv-reports",
    "uzhv_hire_spec": "uzhv-contracts",
    "uzhv_resettle_spec": "uzhv-resettlement",
    "uzhv_hire_resettle_spec": "uzhv-contracts",
    "uzhv_office_spec": "uzhv-appeals",
}


def department_home(role_code: str) -> str | None:
    return DEPARTMENT_HOME.get(role_code)


CARD_VIEW_URLS = frozenset(
    {"uzhv-building-detail", "uzhv-building-modal", "uzhv-premise-detail", "uzhv-premise-modal"}
)
CARD_VIEW_ROLES = frozenset(
    {
        "uzhv_contract_spec",
        "uzhv_queue_spec",
        "uzhv_social_spec",
        "uzhv_inspector",
        "uzhv_orphan_spec",
        "uzhv_appeals_spec",
        "uzhv_office_spec",
    }
)


def url_in_department(role_code: str, url_name: str) -> bool:
    name = url_name or ""
    if role_code in CARD_VIEW_ROLES and name in CARD_VIEW_URLS:
        return True
    prefixes = department_prefixes(role_code)
    if not prefixes:
        return True
    return any(name == prefix or name.startswith(prefix) for prefix in prefixes)


def fund_card_is_limited(role_code: str) -> bool:
    return role_code in CARD_VIEW_ROLES


def fund_edit_denied(role_code: str) -> bool:
    return fund_card_is_limited(role_code)


def can_open_fund_card(role_code: str, building, premise=None) -> bool:
    if not fund_card_is_limited(role_code):
        return True
    from delayu.models_uzhv import (
        HousingAppeal,
        HousingContract,
        HousingCourtCase,
        HousingInspection,
        HousingQueueCase,
        OrphanHousingRecord,
    )

    building_id = building.pk
    premise_id = getattr(premise, "pk", None)
    if role_code == "uzhv_contract_spec":
        rows = HousingContract.objects.filter(premise__building_id=building_id)
        if premise_id:
            rows = rows.filter(premise_id=premise_id)
        return rows.exists()
    if role_code in ("uzhv_queue_spec", "uzhv_social_spec"):
        rows = HousingQueueCase.objects.filter(provided_premise__building_id=building_id)
        if premise_id:
            rows = rows.filter(provided_premise_id=premise_id)
        return rows.exists()
    if role_code == "uzhv_inspector":
        if HousingInspection.objects.filter(building_id=building_id).exists():
            return True
        return HousingCourtCase.objects.filter(building_id=building_id).exists()
    if role_code == "uzhv_orphan_spec":
        rows = OrphanHousingRecord.objects.filter(assigned_premise__building_id=building_id)
        if premise_id:
            rows = rows.filter(assigned_premise_id=premise_id)
        return rows.exists()
    if role_code in ("uzhv_appeals_spec", "uzhv_office_spec"):
        rows = HousingAppeal.objects.filter(building_id=building_id)
        if premise_id:
            rows = HousingAppeal.objects.filter(premise_id=premise_id)
        return rows.exists()
    return False


def perm_for_role(role_code: str, mod_code: str) -> dict:
    spec = ROLE_SPECS.get(role_code, ROLE_SPECS["uzhv_viewer"])
    deny = spec.get("deny") or set()
    if mod_code in deny:
        return {"can_view": False, "can_create": False, "can_change": False, "can_delete": False}
    if mod_code == "M87":
        if spec.get("all_modules"):
            return {
                "can_view": True,
                "can_create": True,
                "can_change": True,
                "can_delete": False,
            }
        return {"can_view": False, "can_create": False, "can_change": False, "can_delete": False}

    if mod_code == "U04":
        if spec.get("all_modules") or mod_code in (spec.get("modules") or ()):
            staff = role_code in SUPPORT_STAFF_ROLES or bool(spec.get("all_modules"))
            return {
                "can_view": True,
                "can_create": True,
                "can_change": staff,
                "can_delete": False,
            }
        return {"can_view": False, "can_create": False, "can_change": False, "can_delete": False}

    if mod_code == "M07":
        # Личный кабинет — только свой профиль, он нужен каждой роли УЖВ.
        return {
            "can_view": True,
            "can_create": False,
            "can_change": True,
            "can_delete": False,
        }

    if spec.get("all_modules"):
        in_set = mod_code in UZHV_MODULE_CODES or mod_code == "M01"
        if not in_set:
            return {
                "can_view": False,
                "can_create": False,
                "can_change": False,
                "can_delete": False,
            }
        # Администратор УЖВ: полный доступ к операционным модулям (кроме deny выше)
        return {
            "can_view": True,
            "can_create": True,
            "can_change": True,
            "can_delete": mod_code in ("M02", "M03", "M73", "M74"),
        }

    modules = spec.get("modules") or ()
    if mod_code not in modules:
        return {"can_view": False, "can_create": False, "can_change": False, "can_delete": False}

    create_spec = spec.get("create")
    change_spec = spec.get("change")
    delete_spec = spec.get("delete") or ()

    def _allow(flag, code):
        if flag is True:
            return True
        if flag is False or flag == ():
            return False
        return code in flag

    return {
        "can_view": True,
        "can_create": _allow(create_spec, mod_code),
        "can_change": _allow(change_spec, mod_code),
        "can_delete": mod_code in delete_spec if isinstance(delete_spec, (tuple, list, set)) else False,
    }

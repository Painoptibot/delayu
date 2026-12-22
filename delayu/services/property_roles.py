"""Модули и матрица ролей контура «АИС Имущество»."""

PROPERTY_MODULES = (
    ("P01", "Реестр имущества", "cases", 131),
    ("P02", "Субъекты и права", "cases", 132),
    ("P03", "Договоры", "cases", 133),
    ("P04", "Начисления", "cases", 134),
    ("P05", "Платежи и расчёты", "cases", 135),
    ("P06", "Претензии и иски", "cases", 136),
    ("P07", "Документы и СЭД", "docs", 137),
    ("P08", "Кабинет балансодержателя", "cases", 138),
    ("P09", "Отчёты и формы", "analytics", 139),
    ("P10", "Внешние интеграции", "cases", 140),
    ("P11", "Перенос данных", "cases", 141),
    ("P12", "Настройки контура", "cases", 142),
    ("P13", "Решения по имуществу", "cases", 143),
    ("P14", "Приватизация и торги", "cases", 144),
    ("P15", "Контроль использования", "cases", 145),
    ("P16", "Обращения и услуги", "cases", 146),
    ("P17", "Кабинет арендатора", "cases", 147),
    ("P18", "Бюджетный учёт", "cases", 148),
    ("P19", "Особый учёт имущества", "cases", 149),
    ("P20", "Земли многодетным семьям", "cases", 150),
    ("P21", "Складской учёт", "cases", 151),
)

CONTOUR_CODES = tuple(code for code, *_ in PROPERTY_MODULES)

PROPERTY_MODULE_CODES = ("M01", "M02", "M03", "M15", "M22", "M24", *CONTOUR_CODES)

_VIEW = "view"
_EDIT = "edit"
_FULL = "full"

ROLE_SPECS: dict[str, dict] = {
    "prop_admin": {
        "label": "Администратор контура",
        "system": True,
        "subsystem_admin": True,
        "modules": {code: _FULL for code in CONTOUR_CODES},
    },
    "prop_registry": {
        "label": "Отдел реестра",
        "modules": {"P01": _FULL, "P02": _FULL, "P03": _VIEW, "P07": _EDIT, "P09": _EDIT, "P10": _EDIT,
                    "P13": _FULL, "P15": _VIEW, "P16": _EDIT, "P19": _FULL, "P21": _VIEW},
    },
    "prop_land": {
        "label": "Отдел земель",
        "modules": {"P01": _EDIT, "P02": _VIEW, "P03": _EDIT, "P04": _EDIT, "P07": _EDIT, "P09": _EDIT, "P10": _EDIT,
                    "P13": _EDIT, "P14": _EDIT, "P15": _FULL, "P16": _EDIT, "P20": _FULL},
    },
    "prop_lease": {
        "label": "Отдел аренды",
        "modules": {
            "P01": _VIEW,
            "P02": _VIEW,
            "P03": _FULL,
            "P04": _EDIT,
            "P05": _EDIT,
            "P06": _VIEW,
            "P07": _EDIT,
            "P09": _EDIT,
            "P10": _EDIT,
            "P14": _EDIT,
            "P15": _EDIT,
            "P16": _EDIT,
            "P17": _FULL,
        },
    },
    "prop_enterprises": {
        "label": "Отдел МУП и учреждений",
        "modules": {"P01": _EDIT, "P02": _EDIT, "P07": _EDIT, "P08": _FULL, "P09": _EDIT, "P10": _EDIT,
                    "P13": _EDIT, "P15": _EDIT, "P21": _EDIT},
    },
    "prop_finance": {
        "label": "Отдел учёта и отчётности",
        "modules": {"P01": _VIEW, "P03": _VIEW, "P04": _FULL, "P05": _FULL, "P06": _VIEW, "P09": _FULL, "P10": _EDIT,
                    "P17": _VIEW, "P18": _FULL, "P21": _FULL},
    },
    "prop_privatization": {
        "label": "Отдел приватизации",
        "modules": {"P01": _EDIT, "P02": _EDIT, "P03": _VIEW, "P07": _EDIT, "P09": _EDIT, "P13": _VIEW, "P14": _FULL},
    },
    "prop_legal": {
        "label": "Юридический отдел",
        "modules": {"P01": _VIEW, "P02": _VIEW, "P03": _VIEW, "P04": _VIEW, "P05": _VIEW, "P06": _FULL, "P07": _EDIT,
                    "P13": _VIEW, "P15": _VIEW, "P19": _EDIT},
    },
    "prop_uzhv": {
        "label": "УЖВ (жилой фонд)",
        "modules": {"P01": _EDIT, "P02": _VIEW, "P09": _VIEW, "P19": _EDIT},
    },
    "prop_viewer": {
        "label": "Просмотр (Горжилхоз, УМК)",
        "modules": {"P01": _VIEW, "P02": _VIEW, "P13": _VIEW},
    },
    "prop_holder": {
        "label": "Балансодержатель",
        "external": True,
        "modules": {"P08": _EDIT},
    },
    "prop_tenant": {
        "label": "Арендатор",
        "external": True,
        "modules": {"P17": _EDIT},
    },
}

_PLATFORM_VIEW = ("M02", "M03", "M15", "M22", "M24")

_NONE = {"can_view": False, "can_create": False, "can_change": False, "can_delete": False}


def perm_for_role(role_code: str, mod_code: str) -> dict:
    spec = ROLE_SPECS.get(role_code)
    if spec is None:
        return dict(_NONE)
    level = (spec.get("modules") or {}).get(mod_code)
    if level is None and mod_code in _PLATFORM_VIEW and not spec.get("external"):
        level = _FULL if spec.get("subsystem_admin") else _VIEW
    if level is None and mod_code == "M01" and spec.get("subsystem_admin"):
        level = _VIEW
    if level is None:
        return dict(_NONE)
    return {
        "can_view": True,
        "can_create": level in (_EDIT, _FULL),
        "can_change": level in (_EDIT, _FULL),
        "can_delete": level == _FULL,
    }

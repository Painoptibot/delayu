"""Права доступа: модуль × подсистема × роль."""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from delayu.menu import get_active_membership
from delayu.models import ModuleCatalog, RoleModulePermission, SubsystemModule

# Пока у роли нет своей строки нового кода, действует прежнее право.
# После миграции строка есть, и коды контура проверяются отдельно.
CONTOUR_ROLE_FALLBACK = {
    "U01": "M22",
    "U02": "M24",
    "U03": "M15",
    "U04": "M12",
    "U05": "U01",
    "I01": "M22",
    "I02": "M15",
    "F01": "M22",
    "F02": "M15",
    "S01": "M37",
    "S02": "M22",
    "P01": "M22",
    "P02": "M22",
    "P03": "M22",
    "P04": "M22",
    "P05": "M22",
    "P06": "M22",
    "P07": "M24",
    "P09": "M15",
    "A01": "M15",
    "A02": "M22",
}


def _module_action(membership, module_code: str, action: str) -> bool:
    if not SubsystemModule.objects.filter(
        subsystem=membership.subsystem,
        module__code=module_code,
        enabled=True,
    ).exists():
        return False
    try:
        module = ModuleCatalog.objects.get(code=module_code)
    except ModuleCatalog.DoesNotExist:
        return False
    from delayu.services.role_inheritance import role_has_action

    return role_has_action(membership.role, module, action)


CITIZEN_ROLE_CODES = frozenset({"citizen", "resident", "fuel_citizen", "uzhv_applicant"})
STAFF_ONLY_MODULES = frozenset({"M01", "M02", "M83"})


def _membership_module_allowed(membership, module_code: str, action: str) -> bool:
    role_code = (getattr(membership.role, "code", "") or "").lower()
    if role_code in CITIZEN_ROLE_CODES and module_code in STAFF_ONLY_MODULES:
        return False
    admin_role = bool(getattr(membership.role, "is_subsystem_admin", False)) or role_code in {
        "admin",
        "uzhv_admin",
    } or role_code.endswith("_admin")
    if admin_role and SubsystemModule.objects.filter(
        subsystem=membership.subsystem, module__code=module_code, enabled=True
    ).exists():
        from delayu.services.licenses import license_allows

        return license_allows(membership, module_code)
    if _module_action(membership, module_code, action):
        from delayu.services.licenses import license_allows

        return license_allows(membership, module_code)
    legacy = CONTOUR_ROLE_FALLBACK.get(module_code)
    if not legacy:
        return False
    if RoleModulePermission.objects.filter(
        role_id=membership.role_id, module__code=module_code
    ).exists():
        return False
    if not _module_action(membership, legacy, action):
        return False
    from delayu.services.licenses import license_allows

    return license_allows(membership, module_code)


def user_can(user, module_code: str, action: str = "view") -> bool:
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    membership = get_active_membership(user)
    if not membership:
        return False
    return _membership_module_allowed(membership, module_code, action)


def membership_can(membership, module_code: str, action: str = "view") -> bool:
    if not membership:
        return False
    if membership.user.is_superuser:
        return True
    return _membership_module_allowed(membership, module_code, action)


def require_module(module_code: str, action: str = "view"):
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not user_can(request.user, module_code, action):
                raise PermissionDenied(f"Нет доступа к модулю {module_code}")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


def get_membership_or_403(request):
    from delayu.menu import get_active_membership

    membership = get_active_membership(request.user)
    if not membership:
        raise PermissionDenied("Нет активной подсистемы")
    return membership


def activate_fuel_membership(user):
    """
    Membership в fuel-подсистеме; если активен другой контур — переключает на fuel.
    """
    from delayu.models import Subsystem, SubsystemMembership

    qs = SubsystemMembership.objects.filter(
        user=user,
        subsystem__industry_template="fuel",
        subsystem__status=Subsystem.Status.ACTIVE,
    ).select_related("subsystem", "organization", "role", "user")
    if not qs.exists():
        return None
    active = get_active_membership(user)
    if active and active.subsystem.industry_template == "fuel":
        return active
    mem = qs.filter(is_default=True).first() or qs.first()
    SubsystemMembership.objects.filter(user=user).update(is_default=False)
    if not mem.is_default:
        mem.is_default = True
        mem.save(update_fields=["is_default"])
    return mem

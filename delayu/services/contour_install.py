"""Постановка контура на пустую базу: пакет, администратор, одно место лицензии."""
from datetime import date

from django.contrib.auth import get_user_model

from delayu.models import ModuleCatalog, Organization, Role, RoleModulePermission, Subsystem, SubsystemMembership, SubsystemModule
from delayu.services.licenses import assign_seat, issue_license
from delayu.services.studio_admin import import_config_package

User = get_user_model()


def install_contour(*, package: dict, username: str, password: str) -> dict:
    info = package.get("subsystem") or {}
    code = (info.get("code") or "").strip()
    name = (info.get("name") or code).strip()
    if not code:
        raise ValueError("В пакете нет кода контура.")
    if Subsystem.objects.filter(code=code).exists():
        raise ValueError("Контур с таким кодом уже есть.")
    subsystem = Subsystem.objects.create(
        code=code,
        name=name,
        status=Subsystem.Status.ACTIVE,
        industry_template=info.get("industry_template") or "generic",
    )
    imported = False
    if package.get("snapshot") is not None or package.get("format") == "delayu-studio-package":
        try:
            import_config_package(subsystem, package, to_draft=True)
            imported = True
        except Exception:
            subsystem.studio_draft = package.get("studio_draft") or {}
            subsystem.studio_has_draft = bool(subsystem.studio_draft)
            subsystem.save(update_fields=["studio_draft", "studio_has_draft"])
    org = Organization.objects.create(subsystem=subsystem, code="main", name=name)
    role = Role.objects.create(subsystem=subsystem, code="admin", name="Администратор контура")
    for module_code in ("M01", "M02", "M83"):
        module, _ = ModuleCatalog.objects.get_or_create(
            code=module_code, defaults={"name": module_code, "group": "core"}
        )
        SubsystemModule.objects.get_or_create(
            subsystem=subsystem, module=module, defaults={"enabled": True}
        )
        RoleModulePermission.objects.get_or_create(
            role=role,
            module=module,
            defaults={"can_view": True, "can_create": True, "can_change": True},
        )
    user = User.objects.create_user(username=username, password=password)
    SubsystemMembership.objects.create(
        user=user, subsystem=subsystem, organization=org, role=role, is_default=True
    )
    lic = issue_license(
        subsystem=subsystem,
        organization=org,
        title=name,
        seats=1,
        valid_from=date.today(),
        valid_until=None,
        support_until=None,
        note="Место первого администратора",
        modules=[],
        issued_by=user,
    )
    assign_seat(lic, user, user)
    return {"subsystem": subsystem, "user": user, "license": lic, "imported": imported}

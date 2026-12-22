"""Общие права экранов АИС УЖВ."""

from django.contrib.auth import get_user_model

from delayu.services.access import get_membership_or_403, user_can

User = get_user_model()

class UzhvSubsystemMixin:
    module_code = "U01"
    page_title = "АИС УЖВ"

    def get_subsystem(self):
        return get_membership_or_403(self.request).subsystem

    def dispatch(self, request, *args, **kwargs):
        from delayu.services.uzhv_journal import ensure_journal_columns
        from delayu.services.uzhv_registry import ensure_fias_column
        from delayu.services.uzhv_roles import ensure_hide_privatization_column
        from delayu.services.uzhv_okrug_register import ensure_okrug_register_storage
        from delayu.services.uzhv_saumi import ensure_saumi_storage

        ensure_hide_privatization_column()
        ensure_fias_column()
        ensure_journal_columns()
        ensure_saumi_storage()
        ensure_okrug_register_storage()
        mem = get_membership_or_403(request)
        if mem.subsystem.industry_template != "uzhv":
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Раздел доступен только в контуре АИС УЖВ")
        match = getattr(request, "resolver_match", None)
        url_name = getattr(match, "url_name", "") or ""
        from delayu.services.uzhv_roles import url_in_department

        role_code = getattr(mem.role, "code", "") or ""
        if url_name and not url_in_department(role_code, url_name):
            from django.core.exceptions import PermissionDenied
            from django.shortcuts import redirect

            from delayu.services.uzhv_roles import department_home

            home = department_home(role_code)
            if url_name == "uzhv-hub" and home:
                return redirect(home)
            raise PermissionDenied("Раздел другого отдела")
        return super().dispatch(request, *args, **kwargs)


def _can(user, action="view"):
    return user_can(user, "U01", action)

"""Доступ к экранам ИРГИГ внутри контура архитектуры края."""

from django.contrib import messages
from django.contrib.auth.mixins import AccessMixin
from django.shortcuts import redirect
from django.utils import translation

from delayu.models import Subsystem
from delayu.services.access import get_membership_or_403

ARCH_TEMPLATE = "arch"


class ArchSubsystemMixin(AccessMixin):
    module_code = "A01"
    page_title = "Архитектура края"

    def get_membership(self):
        if not hasattr(self, "_arch_membership"):
            self._arch_membership = get_membership_or_403(self.request)
        return self._arch_membership

    def get_subsystem(self):
        return self.get_membership().subsystem

    def dispatch(self, request, *args, **kwargs):
        request.LANGUAGE_CODE = "ru"
        translation.activate("ru")
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        membership = get_membership_or_403(request)
        if (
            membership.subsystem.industry_template != ARCH_TEMPLATE
            or membership.subsystem.status != Subsystem.Status.ACTIVE
        ):
            messages.error(request, "Раздел открыт в контуре архитектуры края. Переключите контур.")
            return redirect("platform-home")
        self._arch_membership = membership
        return super().dispatch(request, *args, **kwargs)

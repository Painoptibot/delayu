"""Общие права и помощники экранов контура «АИС Имущество»."""

from django.contrib import messages
from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.utils import translation

from delayu.models import AuditLog, Subsystem
from delayu.services.access import get_membership_or_403, user_can
from delayu.services.property_roles import CONTOUR_CODES

PROPERTY_TEMPLATE = "property"

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
# сессия в контуре — не дольше рабочего дня с последнего сохранения сессии (вход, сообщения)
SESSION_SECONDS = 10 * 3600
LOCAL_PROXY = ("127.0.0.1", "::1")


def client_ip(request) -> str | None:
    """Адрес пользователя; за nginx на этом же сервере — из X-Real-IP."""
    ip = request.META.get("REMOTE_ADDR")
    if ip in LOCAL_PROXY:
        ip = request.META.get("HTTP_X_REAL_IP") or ip
    return ip or None


def audit(request, subsystem, module_code: str, *, response=None, denied: bool = False):
    """Журнал аудита платформы: изменения, выгрузки файлов и отказы в доступе. Значения полей не пишутся — только имена."""
    attachment = response is not None and "attachment" in (response.get("Content-Disposition") or "")
    if not (denied or attachment or request.method in WRITE_METHODS):
        return
    match = request.resolver_match
    view = (match.url_name if match else "") or request.path
    if denied:
        action = "property.denied"
    elif request.method in WRITE_METHODS:
        action = "property.change"
    else:
        action = "property.download"
    payload = {"module": module_code, "view": view, "method": request.method, "path": request.path,
               "status": 403 if denied else response.status_code}
    if request.GET:
        payload["query"] = {key: request.GET.get(key, "")[:200] for key in list(request.GET)[:30]}
    if request.method in WRITE_METHODS:
        payload["fields"] = sorted(key for key in request.POST if key != "csrfmiddlewaretoken")[:60]
        if request.FILES:
            payload["files"] = [f.name[:200] for f in request.FILES.values()][:10]
    AuditLog.objects.create(
        user=request.user if request.user.is_authenticated else None, subsystem=subsystem, action=action,
        model_name=view[:128], object_id=str(match.kwargs.get("pk", "") if match else "")[:64],
        payload=payload, ip_address=client_ip(request),
    )


class PropertySubsystemMixin(AccessMixin):
    module_code = "P01"
    page_title = "АИС Имущество"

    def get_membership(self):
        if not hasattr(self, "_property_membership"):
            self._property_membership = get_membership_or_403(self.request)
        return self._property_membership

    def get_subsystem(self):
        return self.get_membership().subsystem

    def dispatch(self, request, *args, **kwargs):
        # Термины контура (152-ФЗ, НК, 135-ФЗ) не переводятся: пословная подмена даёт «Close периода».
        request.LANGUAGE_CODE = "ru"
        translation.activate("ru")
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        membership = get_membership_or_403(request)
        if (
            membership.subsystem.industry_template != PROPERTY_TEMPLATE
            or membership.subsystem.status != Subsystem.Status.ACTIVE
        ):
            messages.error(request, "Раздел доступен только в активном контуре «АИС Имущество». Переключите контур.")
            return redirect("platform-home")
        self._property_membership = membership
        if request.session.get("_session_expiry") != SESSION_SECONDS:
            request.session.set_expiry(SESSION_SECONDS)
        try:
            response = super().dispatch(request, *args, **kwargs)
        except PermissionDenied:
            audit(request, membership.subsystem, self.module_code, denied=True)
            raise
        audit(request, membership.subsystem, self.module_code, response=response)
        return response


def visible_contour_codes(user) -> list[str]:
    return [code for code in CONTOUR_CODES if user_can(user, code, "view")]

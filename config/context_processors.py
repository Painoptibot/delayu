from django.conf import settings

def my_setting(request):
    return {'MY_SETTING': settings}

def language_code(request):
    return {"LANGUAGE_CODE": request.LANGUAGE_CODE}

def get_cookie(request):
    return {"COOKIES": request.COOKIES}

# Add the 'ENVIRONMENT' setting to the template context
def environment(request):
    return {'ENVIRONMENT': settings.ENVIRONMENT}


def yandex_maps(request):
    return {"yandex_maps_api_key": getattr(settings, "YANDEX_MAPS_API_KEY", "")}


def yandex_metrika(request):
    return {"yandex_metrika_id": getattr(settings, "YANDEX_METRIKA_ID", "")}


def dadata_integration(request):
    enabled = bool(getattr(settings, "DADATA_API_KEY", "").strip())
    if enabled and not getattr(request.user, "is_authenticated", False):
        enabled = False
    return {"dadata_enabled": enabled}


def _support_ended(membership):
    """Красная плашка: дата из DELAYU_SUPPORT_UNTIL либо поле «Поддержка до» лицензии."""
    import os
    from datetime import date, datetime

    raw = os.getenv("DELAYU_SUPPORT_UNTIL", "").strip()
    if raw:
        try:
            until = datetime.strptime(raw, "%Y-%m-%d").date()
        except ValueError:
            until = None
        if until and date.today() > until:
            number = os.getenv("DELAYU_LICENSE_NUMBER", "").strip() or "УЖВ"
            return {"until": until, "number": number}
    if not membership:
        return None
    try:
        from delayu.services.licenses import support_ended_notice
    except Exception:
        return None
    try:
        return support_ended_notice(membership)
    except Exception:
        return None


def delayu_nav(request):
    if not request.user.is_authenticated:
        return {}
    from delayu.menu import get_active_membership, memberships_for_user

    membership = get_active_membership(request.user)
    memberships = list(memberships_for_user(request.user))
    unread = 0
    if membership:
        from delayu.models import Notification

        unread = Notification.objects.filter(
            user=request.user, subsystem=membership.subsystem, is_read=False
        ).count()
    support_ended = _support_ended(membership)
    return {
        "active_membership": membership,
        "user_memberships": memberships,
        "unread_notifications": unread,
        "support_ended": support_ended,
    }


def delayu_tz(request):
    """ТЗ в контексте для страниц входа (без auth)."""
    from delayu.tz_docs import tz_context

    return tz_context()

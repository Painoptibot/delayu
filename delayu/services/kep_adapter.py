"""Отправка запроса КЭП провайдеру. Без провайдера запрос не помечается отправленным."""
from django.conf import settings
from django.utils import timezone


class KepProviderError(ValueError):
    pass


def dispatch(req):
    provider = (getattr(settings, "DELAYU_KEP_PROVIDER", "") or "").strip()
    if not provider:
        raise KepProviderError("Провайдер КЭП не настроен. Запрос не отправлен.")
    if provider == "stub":
        req.external_id = req.external_id or f"KEP-{req.pk}"
        state = "confirmed" if getattr(settings, "DELAYU_KEP_AUTOCONFIRM", False) else "awaiting"
        req.meta = {
            **(req.meta or {}),
            "provider": "stub",
            "provider_state": state,
            "sent_at": timezone.now().isoformat(),
        }
        return req
    raise KepProviderError("Провайдер КЭП не ответил.")


def is_confirmed(req) -> bool:
    return (req.meta or {}).get("provider_state") == "confirmed"

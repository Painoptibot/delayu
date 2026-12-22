"""Адрес аватара пользователя: своё фото, выбранная картинка или запасная."""
from __future__ import annotations


def avatar_url_for(user) -> str:
    from django.conf import settings
    from django.templatetags.static import static

    from delayu.models_business import UserProfile

    fallback = static("img/avatars/1.png")
    if not getattr(user, "is_authenticated", False):
        return fallback
    profile = UserProfile.objects.filter(user=user).only("theme_prefs").first()
    prefs = (profile.theme_prefs if profile else None) or {}
    media = prefs.get("avatar_media") or ""
    if media:
        return settings.MEDIA_URL + media
    static_name = prefs.get("avatar_static") or ""
    if static_name:
        return static(static_name)
    return fallback

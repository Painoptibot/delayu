"""Приём голоса по пункту доработки. Счётчики видят все сотрудники УЖВ."""
import json

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from delayu.services.backlog_vote import cast_vote


@login_required
@require_POST
def backlog_vote(request):
    try:
        if request.content_type and "json" in request.content_type:
            payload = json.loads(request.body.decode() or "{}")
        else:
            payload = request.POST
        result = cast_vote(
            request.user,
            str(payload.get("item") or ""),
            str(payload.get("choice") or ""),
        )
    except PermissionError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=403)
    except (ValueError, json.JSONDecodeError) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    return JsonResponse({"ok": True, **result})

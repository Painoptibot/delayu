"""Экраны ИРГИГ: сводка и договоры о комплексном развитии территорий."""

import json

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from delayu.irgig.base import ArchSubsystemMixin
from delayu.mixins import PlatformLayoutMixin
from delayu.models_irgig import IrgigKrtContract
from delayu.services.invest_mnp import InvestMnpError, fetch_mnp_identify, mnp_map_config
from delayu.services.invest_mnp_store import (
    fgistp_download_brief,
    read_tile_bytes,
    render_live_viewport_png,
    render_viewport_png,
    scheme_catalog,
    store_status,
)
from delayu.services.irgig_ai_chat import (
    CONTEXT_SESSION_KEY,
    ROLE_HINTS,
    ROLE_LABELS,
    STARTERS,
    append_chat_message,
    build_context,
    clear_chat_messages,
    context_strip,
    get_chat_messages,
    normalize_role,
    reply_to_user_message,
)

from delayu.services.irgig_boards import desk_cards
from delayu.services.irgig_contracts import apply_filter, card_context, queue_for, summary

FILTERS = (
    ("all", "Все"),
    ("before", "До договора"),
    ("signed", "Договор есть"),
    ("late", "Просрочка"),
    ("dpt", "ДПТ"),
)


def _contracts(subsystem):
    return IrgigKrtContract.objects.filter(subsystem=subsystem)


class ArchHubView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/hub.html"
    page_title = "Договоры о комплексном развитии территорий"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        rows = _contracts(membership.subsystem)
        role = membership.role.code
        ctx["stats"] = summary(rows)
        ctx["queue"] = queue_for(rows, role)
        ctx["role_code"] = role
        ctx["role_label"] = membership.role.name
        ctx["queue_title"] = (
            "Где нужен контроль департамента"
            if role == "arch_dept"
            else "Что сейчас ведёт институт"
        )
        ctx["desks"] = desk_cards(membership.subsystem)
        return ctx


class ArchContractListView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    module_code = "A02"
    template_name = "arch/contracts.html"
    page_title = "Договоры КРТ"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        selected = self.request.GET.get("show")
        if selected is None:
            selected = self.request.session.get("arch_contract_show") or "all"
        if selected not in {key for key, _label in FILTERS}:
            selected = "all"
        self.request.session["arch_contract_show"] = selected
        mine = self.request.GET.get("mine")
        if mine in {"0", "1"}:
            self.request.session["arch_only_mine"] = mine == "1"
        rows = apply_filter(_contracts(self.get_subsystem()), selected)
        if self.request.session.get("arch_only_mine"):
            role = self.get_membership().role.code
            if role == "arch_dept":
                rows = rows.exclude(risk="ok")
            else:
                rows = rows.exclude(stage="build")
        ctx["contracts"] = rows
        ctx["filters"] = FILTERS
        ctx["selected"] = selected
        ctx["only_mine"] = bool(self.request.session.get("arch_only_mine"))
        ctx["role_label"] = self.get_membership().role.name
        return ctx


class ArchContractDetailView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    module_code = "A02"
    template_name = "arch/contract.html"
    page_title = "Карточка договора КРТ"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = get_object_or_404(
            _contracts(self.get_subsystem()), pk=kwargs["pk"]
        )
        ctx["contract"] = contract
        ctx["card"] = card_context(contract)
        ctx["role_code"] = self.get_membership().role.code
        ctx["page_title"] = contract.number
        return ctx


class ArchAiChatView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/ai_chat.html"
    page_title = "ИИ-чат ИРГИГ"

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        role = normalize_role(request.POST.get("role"), membership)
        contract = self._contract(membership, request.POST.get("contract"))
        context = build_context(subsystem=membership.subsystem, contract=contract, role=role)
        request.session[CONTEXT_SESSION_KEY] = context
        clear_chat_messages(request.session)
        starter = (request.POST.get("starter") or "").strip()
        if starter:
            reply_to_user_message(request=request, context=context, user_text=starter)
        else:
            append_chat_message(
                request.session,
                role="assistant",
                content=(
                    f"Контекст готов: {ROLE_LABELS[role]}. "
                    + (
                        f"Договор {contract.number}."
                        if contract
                        else "Договор не выбран — могу ответить по всему списку."
                    )
                ),
                grounding="card",
            )
        params = f"?role={role}&applied=1"
        if contract:
            params += f"&contract={contract.pk}"
        return redirect(reverse("arch-ai-chat") + params)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        stored = self.request.session.get(CONTEXT_SESSION_KEY)
        explicit = any(self.request.GET.get(key) for key in ("applied", "role", "contract"))
        if explicit or not isinstance(stored, dict) or not stored.get("demo_role"):
            role = normalize_role(self.request.GET.get("role"), membership)
            contract = self._contract(membership, self.request.GET.get("contract"))
            stored = build_context(subsystem=membership.subsystem, contract=contract, role=role)
            self.request.session[CONTEXT_SESSION_KEY] = stored
        else:
            role = stored.get("demo_role") or normalize_role(None, membership)
            selected = stored.get("contract") or {}
            contract = self._contract(membership, str(selected.get("id") or ""))
        ctx.update(
            {
                "demo_role": role,
                "demo_roles": [
                    {"code": code, "label": ROLE_LABELS[code], "hint": ROLE_HINTS[code]}
                    for code in (ROLE_LABELS)
                ],
                "contracts": _contracts(membership.subsystem),
                "selected_contract": contract,
                "starters": STARTERS,
                "context_applied": True,
                "context_strip": context_strip(stored),
                "chat_messages": get_chat_messages(self.request.session),
                "chat_message_url": reverse("arch-ai-chat-message"),
            }
        )
        return ctx

    def _contract(self, membership, raw_pk):
        if not raw_pk:
            return None
        return get_object_or_404(_contracts(membership.subsystem), pk=raw_pk)


class ArchAiChatMessageView(ArchSubsystemMixin, View):
    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        try:
            payload = json.loads(request.body.decode() or "{}")
        except json.JSONDecodeError:
            payload = request.POST
        context = request.session.get(CONTEXT_SESSION_KEY)
        if not context:
            role = normalize_role(None, membership)
            context = build_context(subsystem=membership.subsystem, contract=None, role=role)
            request.session[CONTEXT_SESSION_KEY] = context
        try:
            result = reply_to_user_message(
                request=request,
                context=context,
                user_text=(payload.get("message") or "").strip(),
            )
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        return JsonResponse({"ok": True, **result})


class ArchFgistpMapView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/fgistp.html"
    page_title = "Слой ФГИС ТП"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        cfg = mnp_map_config(self.get_subsystem())
        store = store_status()
        ctx["fgistp_layer"] = cfg["wms_layers"]
        ctx["fgistp_enabled"] = cfg["enabled"]
        ctx["fgistp_store"] = store
        ctx["fgistp_brief"] = fgistp_download_brief()
        ctx["viewport_url"] = reverse("arch-fgistp-viewport")
        ctx["tile_url"] = reverse(
            "arch-fgistp-tile", kwargs={"z": 0, "x": 0, "y": 0}
        ).replace("/0/0/0.png", "/")
        ctx["identify_url"] = reverse("arch-fgistp-identify")
        ctx["schemes_url"] = reverse("arch-fgistp-schemes")
        ctx["yandex_maps_api_key"] = getattr(settings, "YANDEX_MAPS_API_KEY", "") or ""
        from delayu.services.irgig_work import map_points

        ctx["map_points_json"] = json.dumps(map_points(self.get_subsystem()), ensure_ascii=False)
        return ctx


class ArchFgistpViewportView(ArchSubsystemMixin, View):
    """Детальный снимок слоя на текущее окно. Браузер к ФГИС ТП напрямую не ходит."""

    def get(self, request, *args, **kwargs):
        mode = (request.GET.get("mode") or "detail").strip().lower()
        try:
            if mode in {"detail", "live"}:
                content = render_live_viewport_png(
                    bbox=request.GET.get("bbox") or "",
                    width=int(request.GET.get("width") or 800),
                    height=int(request.GET.get("height") or 520),
                )
            else:
                content = render_viewport_png(
                    bbox=request.GET.get("bbox") or "",
                    width=int(request.GET.get("width") or 800),
                    height=int(request.GET.get("height") or 520),
                    mode=mode,
                    zoom=request.GET.get("zoom"),
                    allow_live=True,
                )
        except (InvestMnpError, ValueError, TypeError) as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        response = HttpResponse(content, content_type="image/png")
        response["Cache-Control"] = "public, max-age=120, must-revalidate"
        return response


class ArchFgistpTileView(ArchSubsystemMixin, View):
    """Один тайл локального набора ФГИС ТП. Сетка совпадает с картой Яндекса."""

    def get(self, request, z: int, x: int, y: int, *args, **kwargs):
        try:
            z_i, x_i, y_i = int(z), int(x), int(y)
        except (TypeError, ValueError):
            return HttpResponse(status=400)
        if z_i < 0 or z_i > 18 or x_i < 0 or y_i < 0:
            return HttpResponse(status=400)
        response = HttpResponse(read_tile_bytes(z_i, x_i, y_i), content_type="image/png")
        response["Cache-Control"] = "public, max-age=300, must-revalidate"
        return response


class ArchFgistpIdentifyView(ArchSubsystemMixin, View):
    """Атрибуты объекта слоя в точке щелчка."""

    def get(self, request, *args, **kwargs):
        try:
            features = fetch_mnp_identify(
                bbox=request.GET.get("bbox") or "",
                width=int(request.GET.get("width") or 800),
                height=int(request.GET.get("height") or 520),
                x=int(request.GET.get("x") or 0),
                y=int(request.GET.get("y") or 0),
                subsystem=self.get_subsystem(),
            )
        except (InvestMnpError, ValueError, TypeError) as exc:
            text = str(exc)
            if "getaddrinfo" in text or "Ошибка сети" in text or "Таймаут" in text:
                text = "Атрибуты слоя сейчас недоступны. Тайлы набора на карте остаются."
            return JsonResponse({"error": text, "features": []}, status=200)
        return JsonResponse({"features": features}, json_dumps_params={"ensure_ascii": False})


class ArchFgistpSchemesView(ArchSubsystemMixin, View):
    """Каталог схем края из полученного набора ФГИС ТП."""

    def get(self, request, *args, **kwargs):
        try:
            rows = scheme_catalog()
        except InvestMnpError as exc:
            text = str(exc)
            if "getaddrinfo" in text or "Ошибка сети" in text or "Таймаут" in text:
                text = "Каталог схем сейчас недоступен. На карте остаются тайлы полученного набора."
            return JsonResponse({"error": text, "schemes": []}, status=200)
        return JsonResponse(
            {"schemes": rows, "count": len(rows)},
            json_dumps_params={"ensure_ascii": False},
        )

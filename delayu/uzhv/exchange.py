"""Демонстрационный экран обмена УЖВ с ведомствами."""

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.views import View
from django.views.generic import TemplateView

from delayu.mixins import ModulePermissionMixin
from delayu.services.uzhv_exchange_demo import (
    CHANNELS,
    OBJECT_KINDS,
    TAB_OBJECTS,
    form_exchange_request,
    import_dgh,
    list_records,
    pull_umi,
    sample_dgh_workbook,
    search_objects,
    send_bti,
    send_dgh_request,
    send_smev,
)
from delayu.uzhv.base import UzhvSubsystemMixin, _can


class UzhvInteragencyExchangeView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/interagency_exchange.html"
    page_title = "Обмен с ведомствами"
    required_action = "view"

    def _tab(self):
        tab = (self.request.GET.get("tab") or self.request.POST.get("tab") or "bti").strip()
        return tab if tab in CHANNELS else "bti"

    def _draft(self):
        kind = (self.request.GET.get("object_kind") or self.request.POST.get("object_kind") or "").strip()
        object_id = (self.request.GET.get("object_id") or self.request.POST.get("object_id") or "").strip()
        if not kind or not object_id:
            return None
        return form_exchange_request(
            self.get_subsystem(),
            self._tab(),
            kind,
            object_id,
            self.request.GET.get("info_kind") or self.request.POST.get("info_kind") or "",
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        tab = self._tab()
        allowed = TAB_OBJECTS.get(tab) or ()
        ctx["tab"] = tab
        ctx["channels"] = CHANNELS
        ctx["object_kinds"] = [(code, OBJECT_KINDS[code]) for code in allowed]
        ctx["object_kind"] = (self.request.GET.get("object_kind") or (allowed[0] if allowed else "")).strip()
        if ctx["object_kind"] not in allowed:
            ctx["object_kind"] = allowed[0] if allowed else ""
        ctx["info_kind"] = (self.request.GET.get("info_kind") or "Сведения БТИ").strip()
        ctx["records"] = list_records(self.get_subsystem(), tab)
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["draft"] = None
        ctx["draft_error"] = ""
        if self.request.GET.get("object_id"):
            try:
                ctx["draft"] = self._draft()
            except ValueError as exc:
                ctx["draft_error"] = str(exc)
        return ctx

    def post(self, request):
        if not _can(request.user, "create"):
            messages.error(request, "Недостаточно прав для демонстрационного обмена.")
            return redirect("uzhv-interagency-exchange")
        sub = self.get_subsystem()
        action = (request.POST.get("action") or "").strip()
        tab = self._tab()
        try:
            if action == "dgh":
                result = import_dgh(sub, request.user, request.FILES.get("file"))
                messages.success(
                    request,
                    f"Загружено решений: {result['total']}. Совпало с жилфондом: {result['matched']}.",
                )
                tab = "dgh"
            elif action in {"bti", "dgh-request", "umi", "smev"}:
                draft = form_exchange_request(
                    sub,
                    "dgh" if action == "dgh-request" else action,
                    request.POST.get("object_kind"),
                    request.POST.get("object_id"),
                    request.POST.get("info_kind") or "",
                )
                if action == "bti":
                    send_bti(sub, request.user, draft)
                    messages.success(request, "Запрос в БТИ сформирован, демонстрационный ответ получен.")
                    tab = "bti"
                elif action == "dgh-request":
                    send_dgh_request(sub, request.user, draft)
                    messages.success(request, "Запрос в ДГХ сформирован, демонстрационный ответ получен.")
                    tab = "dgh"
                elif action == "umi":
                    pull_umi(sub, request.user, draft)
                    messages.success(request, "Запрос в АИС УМИ сформирован, демонстрационные дела получены.")
                    tab = "umi"
                else:
                    send_smev(sub, request.user, draft)
                    messages.success(request, "Запрос СМЭВ сформирован, учебный ответ получен.")
                    tab = "smev"
            else:
                messages.error(request, "Неизвестное действие обмена.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect(f"{request.path}?tab={tab}")


class UzhvInteragencyExchangeSampleView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "view"

    def get(self, request):
        payload = sample_dgh_workbook()
        response = HttpResponse(
            payload,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="dgh-demo.xlsx"'
        return response


class UzhvInteragencyExchangeObjectsView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "view"

    def get(self, request):
        return JsonResponse(
            {
                "results": search_objects(
                    self.get_subsystem(),
                    request.GET.get("kind") or "",
                    request.GET.get("q") or "",
                )
            }
        )

"""ИИ-помощник контура: «Спросить реестр», сводка руководителю, разбор обращения, черновики, сверка выписки ЕГРН."""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import TemplateView

from delayu.models_property import PropertyObject
from delayu.models_property_claims import Claim, Lawsuit
from delayu.models_property_requests import PropertyAppeal
from delayu.property.casework import CaseworkView, docx_response
from delayu.services import property_ai as ai

UPLOAD_MAX = 20 * 1024 * 1024
SUMMARY_TTL = 3600


def _upload_error(upload) -> str:
    if upload is None:
        return ""
    if upload.size > UPLOAD_MAX:
        return "Файл больше 20 МБ."
    if not upload.name.lower().endswith((".pdf", ".docx", ".txt")):
        return "Поддерживаются PDF, DOCX и TXT."
    return ""


class AiView(CaseworkView, TemplateView):
    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["ai_status"] = ai.status(self.get_subsystem())
        return ctx


class AskRegistryView(AiView):
    module_code = "P01"
    template_name = "property/ai_ask.html"
    page_title = "Спросить реестр"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        question = (self.request.GET.get("q") or "").strip()[:500]
        ctx.update(question=question, examples=ai.QUESTION_EXAMPLES)
        if question:
            spec, model, offline = ai.question_spec(self.get_subsystem(), self.request.user, question)
            ctx.update(spec=spec, spec_text=ai.describe_spec(spec), result=ai.run_spec(self.get_subsystem(), spec),
                       model=model, offline=offline)
        return ctx


class WeeklySummaryView(AiView):
    module_code = "P09"
    template_name = "property/ai_summary.html"
    page_title = "Сводка руководителю"

    def cache_key(self):
        return f"property-ai-summary:{self.get_subsystem().pk}"

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        if action == "generate":
            cache.set(self.cache_key(), ai.weekly_summary(self.get_subsystem(), request.user), SUMMARY_TTL)
        elif action == "send":
            self.require("create")
            summary = cache.get(self.cache_key())
            if summary is None:
                messages.error(request, "Сначала сформируйте сводку.")
            else:
                sent = ai.send_weekly_summary(self.get_subsystem(), summary)
                messages.success(request, f"Сводка направлена администраторам контура: {sent}.")
        return redirect("property-ai-summary")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(summary=cache.get(self.cache_key()), can_send=self.can("create"))
        return ctx


class AppealParseView(AiView):
    module_code = "P16"
    template_name = "property/ai_appeal_parse.html"
    page_title = "Разбор входящего обращения"

    def post(self, request, *args, **kwargs):
        self.require("create")
        upload = request.FILES.get("file")
        error = _upload_error(upload)
        text = (request.POST.get("text") or "").strip()
        if not error and upload is not None:
            text = (text + "\n" + ai.file_text(upload)).strip()
        if not error and not text:
            error = "Вставьте текст обращения или приложите файл."
        if error:
            messages.error(request, error)
            return redirect("property-appeal-parse")
        data = ai.parse_appeal(self.get_subsystem(), request.user, text)
        params = {k: data[k] for k in ("kind", "applicant_name", "applicant_contact", "cadastral_number", "contract_number",
                                       "summary") if data.get(k)}
        if data.get("applicant"):
            params["applicant"] = data["applicant"]
        if data.get("object"):
            params["object"] = data["object"]
        ctx = self.get_context_data(result=data, text=text,
                                    create_url=reverse("property-appeal-create") + "?" + urlencode(params))
        return self.render_to_response(ctx)


DRAFT_MODELS = {"appeal": PropertyAppeal, "claim": Claim, "lawsuit": Lawsuit}


class DraftView(AiView):
    template_name = "property/ai_draft.html"

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        if kwargs.get("kind") not in ai.DRAFT_KINDS:
            raise Http404
        self.module_code = ai.DRAFT_KINDS[kwargs["kind"]][1]

    def get_object(self):
        model = DRAFT_MODELS[self.kwargs["kind"]]
        return get_object_or_404(model, subsystem=self.get_subsystem(), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        self.require("change")
        obj = self.get_object()
        if request.POST.get("action") == "docx":
            draft = ai.build_draft(self.kwargs["kind"], obj)
            return docx_response(ai.draft_docx(draft.title, request.POST.get("text", "")[:50000]), draft.file_name)
        draft = ai.build_draft(self.kwargs["kind"], obj, user=request.user, generate=True)
        return self.render_to_response(self.get_context_data(draft=draft, obj=obj))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        obj = kwargs.get("obj") or self.get_object()
        draft = kwargs.get("draft") or ai.build_draft(self.kwargs["kind"], obj)
        ctx.update(draft=draft, obj=obj, page_title=f"{draft.title}: {obj}", can_change=self.can("change"))
        return ctx


class EgrnPdfView(AiView):
    module_code = "P01"
    template_name = "property/ai_egrn_pdf.html"

    def get_object(self):
        return get_object_or_404(PropertyObject, subsystem=self.get_subsystem(), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        upload = request.FILES.get("file")
        error = _upload_error(upload) or ("" if upload else "Приложите выписку ЕГРН (PDF).")
        if error:
            messages.error(request, error)
            return redirect("property-object-egrn-pdf", pk=obj.pk)
        result = ai.egrn_pdf_check(obj, upload, request.user)
        return self.render_to_response(self.get_context_data(result=result, file_name=upload.name))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        obj = self.get_object()
        ctx.update(obj=obj, page_title=f"Сверка выписки ЕГРН: {obj.reg_number}")
        return ctx

"""Экраны АИС УЖВ: обращения."""

from django.contrib import messages
from django.db.models import Max, Min
from django.http import HttpResponse, JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView
from delayu.forms_uzhv import (
    HousingAppealForm,
    HousingAppealRegisterForm,
    HousingAppealAttachmentForm,
)
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import HousingAppeal
from delayu.services.access import user_can
from delayu.services.uzhv import filter_appeals, register_housing_appeal
from delayu.services.uzhv_documents import render_appeal_document, text_to_docx_bytes
from delayu.uzhv.base import UzhvSubsystemMixin

class UzhvAppealsListView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    module_code = "U02"
    template_name = "platform/uzhv/appeals_list.html"
    page_title = "Обращения граждан"
    paginate_by = 25

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        get_params = self.request.GET.copy()
        if (
            get_params.get("assignee") == "me"
            and self.request.user.is_authenticated
        ):
            get_params["assignee"] = str(self.request.user.pk)
        qs = filter_appeals(sub, params=get_params)
        page = self.request.GET.get("page", "1")
        paginator = Paginator(qs, self.paginate_by)
        ctx["page_obj"] = paginator.get_page(page)
        ctx["appeals"] = ctx["page_obj"]
        ctx["status_choices"] = HousingAppeal.Status.choices
        ctx["can_create"] = user_can(self.request.user, "M24", "create")
        ctx["can_change"] = user_can(self.request.user, "M24", "change")
        ctx["filter_overdue"] = self.request.GET.get("overdue", "")
        ctx["filter_assignee"] = self.request.GET.get("assignee", "")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "appeals"
        ctx["bulk_status_choices"] = HousingAppeal.Status.choices
        from delayu.services.uzhv_bulk import subsystem_assignees

        ctx["bulk_show_assignee"] = True
        ctx["bulk_assignee_users"] = subsystem_assignees(sub)
        ctx["appeal_assignee_users"] = ctx["bulk_assignee_users"]
        span = HousingAppeal.objects.filter(subsystem=sub).aggregate(
            first=Min("received_at"), last=Max("received_at")
        )
        ctx["appeal_first"] = span["first"]
        ctx["appeal_last"] = span["last"]
        return ctx

class UzhvAppealModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    module_code = "U02"

    def get(self, request, pk):
        sub = self.get_subsystem()
        appeal = get_object_or_404(
            HousingAppeal.objects.select_related(
                "citizen",
                "housing_case",
                "correspondence",
                "outgoing_correspondence",
                "assignee",
            ),
            pk=pk,
            subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_appeal_modal.html",
            {
                "appeal": appeal,
                "can_change": user_can(request.user, "M24", "change"),
            },
        )

class UzhvAppealCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    module_code = "U02"
    template_name = "platform/uzhv/appeal_form.html"
    page_title = "Регистрация обращения"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        ctx.setdefault(
            "form",
            HousingAppealRegisterForm(
                subsystem=sub,
                initial={"received_at": timezone.now().date()},
            ),
        )
        ctx["sla_days"] = HousingAppeal.SLA_DAYS
        from django.urls import reverse

        ctx["classify_preview_url"] = reverse("uzhv-appeal-classify-preview")
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingAppealRegisterForm(request.POST, subsystem=sub)
        if form.is_valid():
            data = form.cleaned_data
            appeal = register_housing_appeal(
                subsystem=sub,
                user=request.user,
                subject=data["subject"],
                body=data.get("body") or "",
                citizen=data.get("citizen"),
                housing_case=data.get("housing_case"),
                assignee=data.get("assignee"),
                received_at=data["received_at"],
            )
            messages.success(
                request,
                f"Обращение {appeal.appeal_number} зарегистрировано. "
                f"Срок ответа: {appeal.due_date:%d.%m.%Y}",
            )
            return redirect("uzhv-appeals")
        return self.render_to_response(self.get_context_data(form=form))

class UzhvAppealUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    module_code = "U02"
    template_name = "platform/uzhv/appeal_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        appeal = get_object_or_404(
            HousingAppeal.objects.select_related(
                "citizen", "housing_case", "correspondence", "outgoing_correspondence", "assignee"
            ),
            pk=self.kwargs["pk"],
            subsystem=sub,
        )
        ctx["appeal"] = appeal
        ctx["page_title"] = appeal.appeal_number
        ctx["sla_days"] = HousingAppeal.SLA_DAYS
        ctx["form"] = kwargs.get("form", HousingAppealForm(instance=appeal, subsystem=sub))
        ctx["attachments"] = appeal.attachments.select_related("uploaded_by").all()
        ctx["attachment_form"] = kwargs.get("attachment_form", HousingAppealAttachmentForm())
        ctx["status_history"] = appeal.status_history.select_related("changed_by").all()[:20]
        from django.urls import reverse

        ctx["classify_preview_url"] = reverse("uzhv-appeal-classify-preview")
        if appeal.pk:
            ctx["draft_response_url"] = reverse("uzhv-appeal-draft-response", kwargs={"pk": appeal.pk})
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        appeal = get_object_or_404(HousingAppeal, pk=pk, subsystem=sub)
        action = request.POST.get("action", "save")

        if action == "attachment":
            form = HousingAppealAttachmentForm(request.POST, request.FILES)
            if form.is_valid():
                att = form.save(commit=False)
                att.appeal = appeal
                att.uploaded_by = request.user
                att.save()
                messages.success(request, "Вложение добавлено")
            else:
                messages.error(request, "Проверьте данные вложения")
            return redirect("uzhv-appeal-edit", pk=appeal.pk)

        if action == "delete_attachment":
            att_id = request.POST.get("attachment_id")
            if att_id:
                appeal.attachments.filter(pk=att_id).delete()
                messages.success(request, "Вложение удалено")
            return redirect("uzhv-appeal-edit", pk=appeal.pk)

        old_status = appeal.status
        form = HousingAppealForm(request.POST, instance=appeal, subsystem=sub)
        if form.is_valid():
            obj = form.save()
            from delayu.services.uzhv_fund_hub import receive_appeal

            receive_appeal(obj)
            from delayu.services.uzhv_appeal_status import record_appeal_status_change

            record_appeal_status_change(
                obj, old_status=old_status, new_status=obj.status, user=request.user
            )
            if obj.status in (HousingAppeal.Status.ANSWERED, HousingAppeal.Status.CLOSED):
                if not obj.answered_at:
                    obj.answered_at = timezone.now().date()
                    obj.save(update_fields=["answered_at"])
                from delayu.services.uzhv_appeals import register_appeal_outgoing

                outgoing = register_appeal_outgoing(obj, user=request.user)
                if obj.correspondence_id:
                    from delayu.models import Correspondence

                    obj.correspondence.status = Correspondence.Status.CLOSED
                    obj.correspondence.save(update_fields=["status"])
                messages.success(
                    request,
                    f"Обращение сохранено. Исходящий ответ: {outgoing.reg_number}",
                )
            else:
                messages.success(request, "Обращение сохранено")
            return redirect("uzhv-appeals")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "appeal": appeal}
        )

class UzhvAppealClassifyPreviewView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """ИИ-классификация при регистрации обращения УЖВ (AI-P0-01)."""

    module_code = "U02"
    required_action = "view"

    def get(self, request):
        from delayu.services.ai import classify_correspondence, is_ai_enabled

        sub = self.get_subsystem()
        if not is_ai_enabled(sub):
            return JsonResponse({"detail": "ai_disabled"}, status=403)
        subject = (request.GET.get("subject") or "").strip()
        body = (request.GET.get("body") or "").strip()
        if len(subject) < 3 and len(body) < 3:
            return JsonResponse({"detail": "subject_too_short"}, status=400)
        result = classify_correspondence(subject, body)
        return JsonResponse(result)

class UzhvAppealDraftResponseView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Черновик ответа на обращение (AI-P0-08)."""

    module_code = "U02"
    required_action = "change"

    def post(self, request, pk):
        from delayu.services import audit
        from delayu.services.ai import draft_appeal_response, is_ai_enabled

        sub = self.get_subsystem()
        if not is_ai_enabled(sub):
            return JsonResponse({"error": "ИИ отключён"}, status=403)
        appeal = get_object_or_404(HousingAppeal, pk=pk, subsystem=sub)
        result = draft_appeal_response(appeal)
        audit.log_action(
            request.user,
            sub,
            "ai.draft_response",
            "HousingAppeal",
            appeal.pk,
            {"theme": result["classification"]["theme"]},
            request,
        )
        from delayu.services.ai import _log

        _log(
            sub,
            request.user,
            "M53",
            appeal.subject,
            result["draft"][:500],
            meta={"appeal_id": appeal.pk},
        )
        return JsonResponse(result)

class UzhvAppealDocumentView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    module_code = "U02"
    required_action = "view"

    def get(self, request, pk):
        appeal = get_object_or_404(
            HousingAppeal.objects.select_related("citizen", "housing_case", "outgoing_correspondence"),
            pk=pk,
            subsystem=self.get_subsystem(),
        )
        from delayu.services.uzhv_documents import (
            build_appeal_document_context,
            get_uzhv_print_template,
            http_print_response,
        )

        fmt = (request.GET.get("format") or request.GET.get("fmt") or "").lower()
        try:
            title, text = render_appeal_document(appeal)
        except KeyError:
            from django.http import Http404

            raise Http404("Шаблон не найден") from None
        tpl = get_uzhv_print_template(appeal.subsystem, "uzhv_appeal_response")
        return http_print_response(
            tpl,
            title,
            text,
            build_appeal_document_context(appeal),
            f"appeal_{appeal.pk}",
            fmt,
        )

__all__ = [
    'UzhvAppealsListView',
    'UzhvAppealModalView',
    'UzhvAppealCreateView',
    'UzhvAppealUpdateView',
    'UzhvAppealClassifyPreviewView',
    'UzhvAppealDraftResponseView',
    'UzhvAppealDocumentView',
]

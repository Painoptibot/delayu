"""Экраны АИС УЖВ: учёт нуждающихся."""

from datetime import date, timedelta
from django.contrib import messages
from django.http import HttpResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import (
    HousingCaseAttachmentForm,
    HousingHouseholdMemberFormSet,
    HousingQueueCaseForm,
)
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import HousingCaseAttachment, HousingQueueCase
from delayu.services.uzhv import next_case_number
from delayu.services.uzhv_case_package import build_case_zip_bytes, build_orphan_package_bytes
from delayu.services.uzhv_documents import render_case_document, text_to_docx_bytes
from delayu.services.uzhv_queue import (
    REGISTRY_MUNICIPAL_CATEGORIES,
    REGISTRY_SPECIAL_CATEGORIES,
    recalculate_housing_queue,
)
from delayu.services.uzhv_low_income import (
    compute_low_income_review_due,
    get_low_income_review_days,
    get_subsistence_minimum,
)
from delayu.services.uzhv_low_income_decision import (
    apply_low_income_calculation,
    reject_low_income_application,
    sync_applicant_to_household,
)
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvCasesListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/cases_list.html"
    page_title = "Учёт нуждающихся"
    context_object_name = "cases"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        from delayu.services.uzhv_overdue import parse_hub_assignee_filter

        assignee_id = parse_hub_assignee_filter(self.request.GET, self.request.user)
        qs = HousingQueueCase.objects.filter(subsystem=sub).select_related(
            "citizen", "assignee"
        )
        if assignee_id:
            qs = qs.filter(assignee_id=assignee_id)
        q = self.request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(case_number__icontains=q)
                | Q(citizen__last_name__icontains=q)
                | Q(citizen__first_name__icontains=q)
            )
        status = self.request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        category = self.request.GET.get("category", "").strip()
        if category:
            qs = qs.filter(category=category)
        registry = self.request.GET.get("registry", "").strip()
        if registry == "municipal":
            qs = qs.filter(category__in=REGISTRY_MUNICIPAL_CATEGORIES)
        elif registry == "special":
            qs = qs.filter(category__in=REGISTRY_SPECIAL_CATEGORIES)
        return qs.order_by("queue_position", "-registered_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_choices"] = HousingQueueCase.Status.choices
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "cases"
        ctx["bulk_status_choices"] = HousingQueueCase.Status.choices
        from delayu.services.uzhv_bulk import subsystem_assignees

        ctx["bulk_show_assignee"] = True
        ctx["bulk_assignee_users"] = subsystem_assignees(self.get_subsystem())
        ctx["filter_assignee"] = self.request.GET.get("assignee", "")
        ctx["filter_category"] = self.request.GET.get("category", "")
        ctx["filter_registry"] = self.request.GET.get("registry", "")
        ctx["category_choices"] = HousingQueueCase.Category.choices
        ctx["can_recalc_queue"] = _can(self.request.user, "change")
        ctx["case_assignee_users"] = ctx["bulk_assignee_users"]
        return ctx

class UzhvQueueRecalcView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request):
        sub = self.get_subsystem()
        dry_run = request.POST.get("dry_run") == "1"
        result = recalculate_housing_queue(sub, dry_run=dry_run)
        mode = " (dry-run)" if dry_run else ""
        messages.success(
            request,
            f"Очередь пересчитана{mode}: в очереди {result.total}, изменено {result.updated}",
        )
        return redirect(request.POST.get("next") or "uzhv-cases")

class UzhvCaseModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        case = get_object_or_404(
            HousingQueueCase.objects.select_related("citizen", "assignee"),
            pk=pk,
            subsystem=sub,
        )
        from delayu.services.uzhv_timeline import build_case_timeline

        return render(
            request,
            "platform/uzhv/_case_modal.html",
            {
                "case": case,
                "can_change": _can(request.user, "change"),
                "timeline": build_case_timeline(case, request=request),
                "appeals_count": case.appeals.count(),
                "attachments_count": case.attachments.count(),
            },
        )

class UzhvCaseCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/case_form.html"
    page_title = "Новое учётное дело"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        ctx["form"] = kwargs.get(
            "form",
            HousingQueueCaseForm(
                subsystem=sub,
                initial={
                    "case_number": next_case_number(sub),
                    "registered_at": timezone.now().date(),
                },
            ),
        )
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingQueueCaseForm(request.POST, subsystem=sub)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.save()
            from delayu.services.uzhv_case_status import record_case_status_change

            record_case_status_change(
                obj,
                old_status="",
                new_status=obj.status,
                user=request.user,
                comment="Создание дела",
            )
            if obj.status in (
                HousingQueueCase.Status.REGISTERED,
                HousingQueueCase.Status.QUEUED,
            ):
                recalculate_housing_queue(sub)
            messages.success(request, f"Дело {obj.case_number} создано")
            return redirect("uzhv-cases")
        ctx = self.get_context_data(form=form)
        return self.render_to_response(ctx)

class UzhvCaseUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/case_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        case = get_object_or_404(HousingQueueCase, pk=self.kwargs["pk"], subsystem=sub)
        ctx["case"] = case
        ctx["page_title"] = f"Редактирование {case.case_number}"
        ctx["form"] = HousingQueueCaseForm(instance=case, subsystem=sub)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        case = get_object_or_404(HousingQueueCase, pk=pk, subsystem=sub)
        form = HousingQueueCaseForm(request.POST, instance=case, subsystem=sub)
        if form.is_valid():
            old_status = case.status
            obj = form.save(commit=False)
            if obj.status == HousingQueueCase.Status.REMOVED and not obj.removed_at:
                obj.removed_at = timezone.now().date()
            obj.save()
            from delayu.services.uzhv_case_status import (
                build_removal_comment,
                record_case_status_change,
            )

            comment = build_removal_comment(obj) if obj.status == HousingQueueCase.Status.REMOVED else ""
            record_case_status_change(
                obj,
                old_status=old_status,
                new_status=obj.status,
                user=request.user,
                comment=comment,
            )
            if old_status != obj.status or "registered_at" in form.changed_data or "category" in form.changed_data:
                recalculate_housing_queue(sub)
            from delayu.services.uzhv_fund_hub import receive_queue_case

            receive_queue_case(obj)
            messages.success(request, "Дело сохранено")
            return redirect("uzhv-cases")
        return self.render_to_response({**self.get_context_data(), "form": form, "case": case})

class UzhvLowIncomeView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/low_income.html"
    page_title = "Расчёт малоимущих"
    required_action = "change"

    def _case(self):
        sub = self.get_subsystem()
        return get_object_or_404(
            HousingQueueCase.objects.select_related("citizen"),
            pk=self.kwargs["pk"],
            subsystem=sub,
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        case = self._case()
        ctx["case"] = case
        ctx["citizen"] = case.citizen
        from delayu.services.uzhv_bulk import subsystem_assignees

        ctx["assignee_users"] = subsystem_assignees(sub)
        ctx["subsistence_minimum"] = get_subsistence_minimum(sub)
        ctx["member_formset"] = kwargs.get(
            "member_formset",
            HousingHouseholdMemberFormSet(instance=case),
        )
        ctx["document_codes"] = [
            ("uzhv_low_income_conclusion", "Заключение о малоимущих"),
            ("uzhv_queue_certificate", "Справка о постановке на учёт"),
            ("uzhv_account_decision", "Решение о постановке / отказе"),
        ]
        ctx["attachments"] = case.attachments.select_related("uploaded_by").all()
        ctx["attachment_form"] = kwargs.get("attachment_form", HousingCaseAttachmentForm())
        ctx["review_days"] = get_low_income_review_days(sub)
        if case.low_income_review_due_at:
            today = timezone.now().date()
            ctx["review_overdue"] = (
                case.low_income_eligible is None and case.low_income_review_due_at < today
            )
            ctx["review_due_soon"] = (
                case.low_income_eligible is None
                and case.low_income_review_due_at >= today
                and case.low_income_review_due_at <= today + timedelta(days=7)
            )
        if case.per_capita_income is not None:
            ctx["last_result"] = {
                "per_capita_income": case.per_capita_income,
                "eligible": case.low_income_eligible,
                "conclusion": case.low_income_conclusion,
                "queue_position": case.queue_position,
            }
        from delayu.services.document_completeness import housing_case_completeness

        ctx["completeness"] = housing_case_completeness(case)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        case = get_object_or_404(HousingQueueCase, pk=pk, subsystem=sub)
        action = request.POST.get("action", "calculate")

        if action == "members":
            formset = HousingHouseholdMemberFormSet(request.POST, instance=case)
            if formset.is_valid():
                formset.save()
                case.household_size = case.household_members.count() or case.household_size
                case.save(update_fields=["household_size", "updated_at"])
                messages.success(request, "Состав семьи сохранён")
            else:
                messages.error(request, "Исправьте ошибки в составе семьи")
                return self.render_to_response(self.get_context_data(member_formset=formset))
            return redirect("uzhv-case-low-income", pk=case.pk)

        if action == "application":
            app_date_raw = request.POST.get("low_income_application_at")
            if app_date_raw:
                app_date = date.fromisoformat(app_date_raw)
                case.low_income_application_at = app_date
                case.low_income_review_due_at = compute_low_income_review_due(app_date, sub)
                case.save(
                    update_fields=[
                        "low_income_application_at",
                        "low_income_review_due_at",
                        "updated_at",
                    ]
                )
                messages.success(
                    request,
                    f"Заявление зарегистрировано, срок рассмотрения до "
                    f"{case.low_income_review_due_at:%d.%m.%Y}",
                )
            else:
                messages.error(request, "Укажите дату заявления")
            return redirect("uzhv-case-low-income", pk=case.pk)

        if action == "upload":
            form = HousingCaseAttachmentForm(request.POST, request.FILES)
            if form.is_valid():
                att = form.save(commit=False)
                att.case = case
                att.uploaded_by = request.user
                att.save()
                messages.success(request, "Вложение загружено")
            else:
                messages.error(request, "Не удалось загрузить файл")
                return self.render_to_response(self.get_context_data(attachment_form=form))
            return redirect("uzhv-case-low-income", pk=case.pk)

        if action == "delete_attachment":
            att_id = request.POST.get("attachment_id")
            if att_id:
                HousingCaseAttachment.objects.filter(pk=att_id, case=case).delete()
                messages.success(request, "Вложение удалено")
            return redirect("uzhv-case-low-income", pk=case.pk)

        if action == "sync_applicant":
            sync_applicant_to_household(case)
            case.household_size = case.household_members.count() or case.household_size
            case.save(update_fields=["household_size", "updated_at"])
            messages.success(request, "Заявитель добавлен в состав семьи")
            return redirect("uzhv-case-low-income", pk=case.pk)

        if action == "assign":
            from delayu.services.uzhv_bulk import subsystem_assignees

            raw = request.POST.get("assignee", "").strip()
            user_id = int(raw) if raw.isdigit() else None
            if user_id and not subsystem_assignees(sub).filter(pk=user_id).exists():
                messages.error(request, "Недопустимый исполнитель")
            else:
                case.assignee_id = user_id
                case.save(update_fields=["assignee", "updated_at"])
                messages.success(request, "Исполнитель назначен")
            return redirect("uzhv-case-low-income", pk=case.pk)

        if action == "reject":
            reject_low_income_application(case, user=request.user)
            messages.success(request, "Зафиксирован отказ, дело снято с учёта")
            return redirect("uzhv-cases")

        if action == "calculate":
            result = apply_low_income_calculation(
                case,
                subsystem=sub,
                monthly_income=request.POST.get("monthly_income") or 0,
                household_size=int(request.POST.get("household_size") or 1),
                property_value=request.POST.get("property_value") or 0,
                user=request.user,
            )
            if result["eligible"]:
                messages.success(
                    request,
                    f"Признан малоимущим. Очерёдность после пересчёта: "
                    f"{case.queue_position or '—'}",
                )
            else:
                messages.warning(request, "Критерии малоимущих не выполнены")
            return redirect("uzhv-case-low-income", pk=case.pk)

        messages.error(request, "Неизвестное действие")
        return redirect("uzhv-case-low-income", pk=case.pk)

class UzhvCaseDocumentView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "view"

    def get(self, request, pk, code):
        case = get_object_or_404(
            HousingQueueCase.objects.select_related("citizen"),
            pk=pk,
            subsystem=self.get_subsystem(),
        )
        from delayu.services.uzhv_documents import (
            build_case_document_context,
            get_uzhv_print_template,
            http_print_response,
        )

        fmt = (request.GET.get("format") or request.GET.get("fmt") or "").lower()
        try:
            title, text = render_case_document(case, code)
        except KeyError:
            from django.http import Http404

            raise Http404("Шаблон не найден") from None
        tpl = get_uzhv_print_template(case.subsystem, code)
        return http_print_response(
            tpl, title, text, build_case_document_context(case), code, fmt
        )

class UzhvCaseZipView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "view"

    def get(self, request, pk):
        case = get_object_or_404(
            HousingQueueCase.objects.select_related("citizen").prefetch_related(
                "household_members", "attachments", "appeals", "interagency_requests"
            ),
            pk=pk,
            subsystem=self.get_subsystem(),
        )
        if case.category == HousingQueueCase.Category.ORPHAN:
            data = build_orphan_package_bytes(case)
            prefix = "orphan"
        else:
            data = build_case_zip_bytes(case)
            prefix = "case"
        resp = HttpResponse(data, content_type="application/zip")
        resp["Content-Disposition"] = (
            f'attachment; filename="{prefix}_{case.case_number}.zip"'
        )
        return resp

__all__ = [
    'UzhvCasesListView',
    'UzhvQueueRecalcView',
    'UzhvCaseModalView',
    'UzhvCaseCreateView',
    'UzhvCaseUpdateView',
    'UzhvLowIncomeView',
    'UzhvCaseDocumentView',
    'UzhvCaseZipView',
]

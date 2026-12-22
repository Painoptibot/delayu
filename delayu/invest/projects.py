"""Экраны инвестконтура: проекты."""

from io import BytesIO
import re
from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView
from django.views.generic.base import ContextMixin
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from delayu.forms_invest import (
    InvestProjectForm,
    InvestProjectWizardStep1Form,
    InvestProjectWizardStep2Form,
    InvestProjectWizardStep3Form,
    InvestSupportTrackItemForm,
    OKVED_INDUSTRIES,
)
from delayu.mixins import ModulePermissionMixin
from delayu.models import AuditLog
from delayu.models_invest import (
    InvestPackageItem,
    InvestProject,
    InvestProjectComment,
    InvestProjectSite,
)
from delayu.services.access import user_can
from delayu.services import audit
from delayu.services.invest_dashboard import project_sla_risk
from delayu.services.invest_dedup import inn_is_valid
from delayu.services.invest_opendata import run_project_verification
from delayu.services.invest_opendata.orchestrator import InvestOpenDataError
from delayu.services.invest_bitrix import (
    InvestBitrixError,
    push_project_to_bitrix,
    resolve_bitrix_stage_conflict,
)
from delayu.services.invest_gates import can_push_to_bitrix, compute_completeness, gate_blockers
from delayu.services.invest_flags import flag_enabled
from delayu.services.invest_package import ensure_package
from delayu.services.invest_scope import projects_for_membership, sites_for_membership
from delayu.services.invest_pipeline import auto_smev_enrich_site
from delayu.invest.base import (
    PROJECT_WIZARD_SESSION_KEY,
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
    _forbidden_with_message,
    _with_odysseus_cta,
    _stage_to_funnel,
    _can_bulk_update_stage,
    _completeness_actions,
    _open_stop_factors,
    _passport_pdf_fonts,
    _with_opendata_context,
)

class InvestProjectListView(InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestProject
    template_name = "invest/projects_list.html"
    context_object_name = "projects"
    page_title = "Инвестпроекты"
    paginate_by = 25

    def get_queryset(self):
        return projects_for_membership(self.get_membership()).select_related("organization", "owner")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        ctx["can_create_project"] = user_can(self.request.user, self.module_code, "create")
        ctx["can_bulk_stage"] = user_can(self.request.user, self.module_code, "change") and _can_bulk_update_stage(
            self.request.user, membership
        )
        ctx["bulk_stage_choices"] = [
            (stage, InvestProjectForm.STAGE_LABELS.get(stage, stage))
            for stage in _stage_to_funnel()
        ]
        return ctx

class InvestProjectBulkStageView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        if not _can_bulk_update_stage(request.user, membership):
            return _forbidden_with_message(request, "Массовая смена стадии доступна только администратору или департаменту")

        project_ids = request.POST.getlist("project_ids")
        new_stage = (request.POST.get("stage") or request.POST.get("new_stage") or "").strip()
        target_funnel = _stage_to_funnel().get(new_stage)
        if not project_ids or not target_funnel:
            messages.error(request, "Выберите проекты и корректную стадию.")
            return redirect(reverse("invest-projects"))

        projects = list(projects_for_membership(membership).filter(pk__in=project_ids).select_related("organization"))
        if len(projects) != len(set(project_ids)):
            messages.error(request, "Часть проектов недоступна в текущем контуре.")
            return redirect(reverse("invest-projects"))
        if any(project.funnel != target_funnel for project in projects):
            messages.error(request, "Массовая смена стадии разрешена только внутри той же воронки.")
            return redirect(reverse("invest-projects"))

        with transaction.atomic():
            for project in projects:
                old_stage = project.stage
                if old_stage == new_stage:
                    continue
                project.stage = new_stage
                project.save(update_fields=["stage", "updated_at"])
                audit.log_action(
                    request.user,
                    membership.subsystem,
                    "invest.project.bulk_stage",
                    model_name="InvestProject",
                    object_id=project.pk,
                    payload={"old_stage": old_stage, "new_stage": new_stage},
                    request=request,
                )
        messages.success(request, f"Стадия обновлена для {len(projects)} проектов.")
        return redirect(reverse("invest-projects"))

class InvestProjectDetailView(InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestProject
    template_name = "invest/project_detail.html"
    context_object_name = "project"
    page_title = "Инвестпроект"

    def get_queryset(self):
        return projects_for_membership(self.get_membership()).select_related("organization", "owner")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        membership = self.get_membership()
        project = self.object
        package = ensure_package(project)
        items = list(package.items.order_by("id"))
        required = [i for i in items if i.required]
        ready = sum(1 for i in required if i.status == InvestPackageItem.Status.ATTACHED)
        ctx["can_change_project"] = user_can(self.request.user, self.module_code, "change")
        ctx["site_links"] = project.site_links.select_related("site", "site__organization").order_by("role", "id")
        ctx["roadmap_items"] = project.roadmap_items.select_related("owner").order_by("due_at", "code")
        ctx["support_track_items"] = project.support_track_items.order_by("due_at", "created_at")
        ctx["support_track_form"] = InvestSupportTrackItemForm()
        ctx["protocols"] = project.protocols.select_related("document").order_by("-signed_at", "-created_at")
        ctx["oiv_approvals"] = project.oiv_approvals.order_by("due_at", "agency_name")
        ctx["stop_factors"] = project.stop_factors.order_by("status", "created_at")
        ctx["open_stop_factors"] = _open_stop_factors(project)
        ctx["package"] = package
        ctx["package_items"] = items
        ctx["package_ready"] = f"{ready}/{len(required)}" if required else "—"
        blockers = gate_blockers(project)
        can_push, bitrix_blockers = can_push_to_bitrix(project)
        ctx["bitrix_can_push"] = can_push
        ctx["bitrix_blockers"] = bitrix_blockers
        ctx["bitrix_stage_conflict"] = (project.external_ids or {}).get("bitrix_stage_conflict")
        ctx["inn_check"] = {
            "inn": (project.external_ids or {}).get("investor_inn", ""),
            "valid": (project.external_ids or {}).get("investor_inn_valid"),
            "checked_at": (project.external_ids or {}).get("investor_inn_checked_at"),
        }
        ctx["completeness_pct"] = compute_completeness(project)
        ctx["completeness_actions"] = _completeness_actions(project, blockers)
        ctx["sla_risk"] = project_sla_risk(project)
        ctx["handoff_stop_factor_blocked"] = _open_stop_factors(project).exists()
        ctx["audit_logs"] = AuditLog.objects.filter(
            subsystem=project.subsystem,
            model_name__iexact="InvestProject",
            object_id=str(project.pk),
        )[:20]
        ctx["project_comments"] = project.comments.select_related("author")
        ctx["can_comment_project"] = user_can(self.request.user, self.module_code, "change")
        _with_opendata_context(
            ctx,
            entity=project,
            verify_url=reverse("invest-verification-project", args=[project.pk]),
            can_verify=ctx["can_change_project"],
        )
        return _with_odysseus_cta(self.request, ctx, membership=membership, project=project)

class InvestInvestorProjectView(InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestProject
    template_name = "invest/investor_project_view.html"
    context_object_name = "project"
    page_title = "Investor view"

    def get_queryset(self):
        return projects_for_membership(self.get_membership()).select_related("organization")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["limited_fields"] = [
            ("Код", self.object.code),
            ("Проект", self.object.name),
            ("Инвестор", self.object.investor_name or "—"),
            ("Отрасль", self.object.industry or "—"),
            ("Стадия", self.object.stage),
            ("Воронка", self.object.get_funnel_display()),
            ("МО / территория", self.object.organization.name),
            ("Инвестиции, млн руб.", self.object.investment_amount or "—"),
            ("Рабочие места", self.object.jobs_count or "—"),
        ]
        return ctx

class InvestProjectCommentAddView(InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["pk"])
        body = (request.POST.get("body") or "").strip()
        if body:
            InvestProjectComment.objects.create(project=project, author=request.user, body=body)
            messages.success(request, "Комментарий добавлен.")
        else:
            messages.warning(request, "Введите текст комментария.")
        return redirect(reverse("invest-project-detail", args=[project.pk]))

class InvestProjectInnCheckView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["pk"])
        raw_inn = ""
        if project.investor_entity_id:
            raw_inn = project.investor_entity.inn
        raw_inn = raw_inn or (project.external_ids or {}).get("investor_inn", "")
        normalized = re.sub(r"\D", "", raw_inn or "")
        valid = inn_is_valid(normalized)
        external_ids = dict(project.external_ids or {})
        external_ids.update(
            {
                "investor_inn": normalized,
                "investor_inn_valid": valid,
                "investor_inn_checked_at": timezone.now().isoformat(),
            }
        )
        project.external_ids = external_ids
        project.save(update_fields=["external_ids", "updated_at"])
        if valid:
            try:
                run = run_project_verification(project, user=request.user)
                hard = int((run.summary or {}).get("hard_count") or 0)
                messages.success(
                    request,
                    f"ИНН валиден. Проверка открытых данных: источников "
                    f"{(run.summary or {}).get('sources_ok', 0)}/{(run.summary or {}).get('sources_total', 0)}"
                    f", жёстких {hard}.",
                )
            except InvestOpenDataError as exc:
                messages.success(request, "ИНН проверен: контрольная сумма корректна.")
                messages.error(request, f"Открытые данные: {exc}")
        else:
            messages.error(request, "ИНН проверен: значение не прошло контрольную проверку.")
        return redirect(reverse("invest-project-detail", args=[project.pk]) + "#opendata-results")

class InvestProjectPassportView(InvestSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, *args, **kwargs):
        project = get_object_or_404(
            projects_for_membership(self.get_membership()).select_related("organization", "owner"),
            pk=kwargs["pk"],
        )
        buffer = BytesIO()
        pdf = canvas.Canvas(buffer, pagesize=A4)
        width, height = A4
        regular_font, bold_font = _passport_pdf_fonts()
        y = height - 48
        pdf.setFont(bold_font, 16)
        pdf.drawString(48, y, "Invest project passport")
        y -= 32
        pdf.setFont(regular_font, 10)

        rows = [
            ("Code", project.code),
            ("Name", project.name),
            ("Investor", project.investor_name or "-"),
            ("Stage", project.stage),
            ("Organization", project.organization.name if project.organization_id else "-"),
            (
                "Investments",
                str(project.investment_amount) if project.investment_amount is not None else "-",
            ),
            ("Jobs", str(project.jobs_count) if project.jobs_count is not None else "-"),
        ]
        for label, value in rows:
            pdf.setFont(bold_font, 10)
            pdf.drawString(48, y, f"{label}:")
            pdf.setFont(regular_font, 10)
            pdf.drawString(150, y, str(value))
            y -= 18

        y -= 8
        pdf.setFont(bold_font, 12)
        pdf.drawString(48, y, "Sites")
        y -= 18
        pdf.setFont(regular_font, 10)
        site_links = project.site_links.select_related("site").order_by("role", "id")
        if not site_links.exists():
            pdf.drawString(48, y, "-")
        for link in site_links:
            site = link.site
            summary = f"{site.cadastral_number} | {site.name} | {site.address or '-'} | {link.role}"
            pdf.drawString(48, y, summary[:110])
            y -= 16
            if y < 64:
                pdf.showPage()
                pdf.setFont(regular_font, 10)
                y = height - 48

        pdf.showPage()
        pdf.save()
        response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{project.code}-passport.pdf"'
        return response

class InvestProjectSupportAddView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["pk"])
        form = InvestSupportTrackItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.project = project
            item.save()
            messages.success(request, "Мера поддержки добавлена.")
        else:
            messages.error(request, "Проверьте поля меры поддержки.")
        return redirect(reverse("invest-project-detail", args=[project.pk]))

class InvestProjectBitrixPushView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["pk"])
        try:
            result = push_project_to_bitrix(project=project, force=False)
        except InvestBitrixError as exc:
            messages.error(request, str(exc))
        else:
            if result.get("pushed"):
                messages.success(request, "Проект отправлен в Bitrix.")
            else:
                messages.warning(request, "Отправка в Bitrix заблокирована: " + ", ".join(result.get("blockers") or []))
        return redirect(reverse("invest-project-detail", args=[project.pk]))

class InvestProjectBitrixConflictView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["pk"])
        resolution = request.POST.get("resolution") or ""
        try:
            result = resolve_bitrix_stage_conflict(project=project, resolution=resolution)
        except InvestBitrixError as exc:
            messages.error(request, str(exc))
        else:
            if result.get("resolved"):
                messages.success(request, "Конфликт стадий Bitrix/Delayu разрешён.")
            else:
                messages.info(request, "Активного конфликта стадий нет.")
        return redirect(reverse("invest-project-detail", args=[project.pk]))

class InvestProjectWizardView(
    InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, ContextMixin, View
):
    """Multi-step View: ContextMixin needed so PlatformLayoutMixin can set layout_path."""

    template_name = "invest/project_wizard.html"
    required_action = "create"
    page_title = "Мастер нового инвестпроекта"

    def _step(self):
        raw = self.request.POST.get("step") or self.request.GET.get("step") or "1"
        return raw if raw in {"1", "2", "3"} else "1"

    def _session_data(self):
        return dict(self.request.session.get(PROJECT_WIZARD_SESSION_KEY) or {})

    def _save_session_data(self, data):
        self.request.session[PROJECT_WIZARD_SESSION_KEY] = data
        self.request.session.modified = True

    def _form_for_step(self, step, data=None):
        membership = self.get_membership()
        initial = self._session_data()
        if step == "1":
            return InvestProjectWizardStep1Form(data=data, initial=initial.get("step1"), membership=membership)
        if step == "2":
            return InvestProjectWizardStep2Form(data=data, initial=initial.get("step2"), membership=membership)
        return InvestProjectWizardStep3Form(data=data, initial=initial.get("step3"))

    def _render(self, step, form):
        return render(
            self.request,
            self.template_name,
            self.get_context_data(
                form=form,
                step=step,
                step_number=int(step),
                wizard_data=self._session_data(),
            ),
        )

    def get(self, request, *args, **kwargs):
        step = self._step()
        if step != "1" and not self._session_data().get("step1"):
            return redirect(reverse("invest-project-wizard"))
        return self._render(step, self._form_for_step(step))

    def post(self, request, *args, **kwargs):
        step = self._step()
        if step != "1" and not self._session_data().get("step1"):
            return redirect(reverse("invest-project-wizard"))

        form = self._form_for_step(step, data=request.POST)
        if not form.is_valid():
            return self._render(step, form)

        data = self._session_data()
        if step == "1":
            organization = form.cleaned_data["organization"]
            data["step1"] = {
                "organization": organization.pk,
                "code": form.cleaned_data["code"],
                "name": form.cleaned_data["name"],
                "investor_name": form.cleaned_data["investor_name"],
            }
            self._save_session_data(data)
            return redirect(f"{reverse('invest-project-wizard')}?step=2")

        if step == "2":
            site = form.cleaned_data.get("site")
            data["step2"] = {"site": site.pk if site else ""}
            self._save_session_data(data)
            return redirect(f"{reverse('invest-project-wizard')}?step=3")

        project = self._create_project_from_session(form.cleaned_data)
        request.session.pop(PROJECT_WIZARD_SESSION_KEY, None)
        request.session.modified = True
        if flag_enabled(project.subsystem, "auto_smev"):
            for link in project.site_links.select_related("site"):
                auto_smev_enrich_site(link.site, user=request.user)
        messages.success(request, "Инвестпроект создан через мастер.")
        return redirect(reverse("invest-project-detail", args=[project.pk]))

    def _create_project_from_session(self, cleaned_step3):
        membership = self.get_membership()
        data = self._session_data()
        step1 = data["step1"]
        project = InvestProject.objects.create(
            subsystem=membership.subsystem,
            organization_id=step1["organization"],
            code=step1["code"],
            name=step1["name"],
            investor_name=step1.get("investor_name", ""),
            funnel=InvestProject.Funnel.ATTRACTION,
            stage="lead",
            owner=self.request.user,
            municipality_notes=cleaned_step3.get("package_note", ""),
        )
        site_id = (data.get("step2") or {}).get("site")
        if site_id:
            site = get_object_or_404(sites_for_membership(membership), pk=site_id)
            InvestProjectSite.objects.create(
                project=project,
                site=site,
                role=InvestProjectSite.Role.PROPOSED,
            )
        return project

class InvestProjectCreateView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, CreateView):
    model = InvestProject
    form_class = InvestProjectForm
    template_name = "invest/project_form.html"
    page_title = "Новый инвестпроект"
    required_action = "create"
    success_url = reverse_lazy("invest-projects")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["okved_industries"] = OKVED_INDUSTRIES
        return ctx

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["membership"] = self.get_membership()
        return kwargs

    def form_valid(self, form):
        form.instance.subsystem = self.get_subsystem()
        form.instance.funnel = InvestProject.Funnel.ATTRACTION
        membership = self.get_membership()
        if membership.role.code == "invest_mo":
            form.instance.organization = membership.organization
        if form.instance.owner_id is None:
            form.instance.owner = self.request.user
        messages.success(self.request, "Инвестпроект создан.")
        return super().form_valid(form)

class InvestProjectUpdateView(InvestSubsystemMixin, ModulePermissionMixin, UpdateView):
    model = InvestProject
    form_class = InvestProjectForm
    template_name = "invest/project_form.html"
    context_object_name = "project"
    page_title = "Редактирование инвестпроекта"
    required_action = "change"

    def get_queryset(self):
        return projects_for_membership(self.get_membership()).select_related("organization", "owner")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["membership"] = self.get_membership()
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["okved_industries"] = OKVED_INDUSTRIES
        return ctx

    def get_success_url(self):
        return reverse_lazy("invest-project-detail", args=[self.object.pk])

    def form_valid(self, form):
        messages.success(self.request, "Инвестпроект обновлён.")
        return super().form_valid(form)

__all__ = [
    'InvestProjectListView',
    'InvestProjectBulkStageView',
    'InvestProjectDetailView',
    'InvestInvestorProjectView',
    'InvestProjectCommentAddView',
    'InvestProjectInnCheckView',
    'InvestProjectPassportView',
    'InvestProjectSupportAddView',
    'InvestProjectBitrixPushView',
    'InvestProjectBitrixConflictView',
    'InvestProjectWizardView',
    'InvestProjectCreateView',
    'InvestProjectUpdateView',
]

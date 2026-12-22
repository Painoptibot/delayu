"""Экраны инвестконтура: передачи и пакеты."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, ListView
from delayu.mixins import ModulePermissionMixin
from delayu.models import DocumentFile
from delayu.models_invest import InvestHandoff, InvestPackageItem, InvestProject
from delayu.services.access import user_can
from delayu.services.invest_handoff import (
    InvestHandoffError,
    RETURN_REASON_TEMPLATES,
    accept_handoff,
    request_handoff,
    resolve_return_comment,
    return_handoff,
)
from delayu.services.invest_package import ensure_package, set_item_status
from delayu.services.invest_scope import projects_for_membership
from delayu.invest.base import (
    InvestSubsystemMixin,
    InvestForbiddenResponseMixin,
    _membership_has_role,
    _forbidden_with_message,
)

class InvestHandoffListView(InvestSubsystemMixin, ModulePermissionMixin, ListView):
    model = InvestHandoff
    template_name = "invest/handoffs_list.html"
    context_object_name = "handoffs"
    page_title = "Передачи в сопровождение"
    paginate_by = 25

    def get_queryset(self):
        projects = projects_for_membership(self.get_membership())
        return (
            InvestHandoff.objects.filter(project__in=projects)
            .select_related("project", "project__organization", "requested_by", "decided_by")
            .order_by("-created_at")
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change_handoff"] = user_can(self.request.user, self.module_code, "change")
        ctx["return_reason_templates"] = RETURN_REASON_TEMPLATES
        return ctx

class InvestHandoffRequestView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"
    allowed_role_codes = {"invest_agency", "invest_admin"}

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        if not _membership_has_role(membership, self.allowed_role_codes):
            return _forbidden_with_message(request, "Передачу может запросить только агентство")
        project = get_object_or_404(projects_for_membership(membership), pk=kwargs["pk"])
        try:
            request_handoff(project=project, user=request.user, comment=request.POST.get("comment", ""))
        except InvestHandoffError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Передача запрошена.")
        return redirect(reverse("invest-handoffs"))

class InvestHandoffDecisionView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"
    allowed_role_codes = {"invest_dept", "invest_admin"}
    decision = ""
    success_message = ""

    def get_handoff(self):
        projects = projects_for_membership(self.get_membership())
        return get_object_or_404(InvestHandoff.objects.filter(project__in=projects), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        membership = self.get_membership()
        if not _membership_has_role(membership, self.allowed_role_codes):
            return _forbidden_with_message(request, "Решение по передаче доступно только департаменту")
        handoff = self.get_handoff()
        try:
            if self.decision == "accept":
                accept_handoff(handoff=handoff, user=request.user)
            else:
                return_handoff(
                    handoff=handoff,
                    user=request.user,
                    comment=resolve_return_comment(
                        template_key=request.POST.get("comment_template", ""),
                        comment=request.POST.get("comment", ""),
                        fallback=handoff.comment,
                    ),
                )
        except InvestHandoffError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, self.success_message)
        return redirect(reverse("invest-handoffs"))

class InvestHandoffAcceptView(InvestHandoffDecisionView):
    decision = "accept"
    success_message = "Передача принята."

class InvestHandoffReturnView(InvestHandoffDecisionView):
    decision = "return"
    success_message = "Передача возвращена."

class InvestPackageDetailView(InvestSubsystemMixin, ModulePermissionMixin, DetailView):
    model = InvestProject
    template_name = "invest/package_detail.html"
    context_object_name = "project"
    page_title = "Пакет передачи"

    def get_queryset(self):
        return projects_for_membership(self.get_membership()).select_related("organization", "owner")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        package = ensure_package(self.object)
        ctx["package"] = package
        ctx["items"] = package.items.select_related("document").order_by("id")
        ctx["snapshots"] = package.snapshots.select_related("handoff").order_by("-created_at")
        ctx["status_choices"] = InvestPackageItem.Status.choices
        ctx["can_change_package"] = user_can(self.request.user, self.module_code, "change")
        ctx["recent_documents"] = DocumentFile.objects.filter(
            subsystem=self.get_subsystem(),
            is_current=True,
        ).order_by("-created_at")[:25]
        return ctx

class InvestPackageItemUpdateView(InvestForbiddenResponseMixin, InvestSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def post(self, request, *args, **kwargs):
        project = get_object_or_404(projects_for_membership(self.get_membership()), pk=kwargs["project_pk"])
        package = ensure_package(project)
        item = get_object_or_404(package.items, pk=kwargs["item_pk"])
        status = request.POST.get("status")
        if status not in InvestPackageItem.Status.values:
            messages.error(request, "Некорректный статус пункта пакета.")
        else:
            document = None
            document_id = request.POST.get("document")
            if document_id:
                document = get_object_or_404(DocumentFile, pk=document_id, subsystem=self.get_subsystem())
            set_item_status(item, status, request.FILES.get("file"), document)
            messages.success(request, "Пункт пакета обновлён.")
        return redirect(reverse("invest-package-detail", args=[project.pk]))

__all__ = [
    'InvestHandoffListView',
    'InvestHandoffRequestView',
    'InvestHandoffDecisionView',
    'InvestHandoffAcceptView',
    'InvestHandoffReturnView',
    'InvestPackageDetailView',
    'InvestPackageItemUpdateView',
]

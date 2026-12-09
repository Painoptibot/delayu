"""Одно дело КРТ: шаг, записка, ведомства, пакет, обмены, журнал."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import TemplateView

from delayu.irgig.base import ArchSubsystemMixin
from delayu.irgig.views import _contracts
from delayu.mixins import PlatformLayoutMixin
from delayu.models_irgig import IrgigAgencyRequest, IrgigMuniPackage, IrgigNote, IrgigWorkGroup
from delayu.services.irgig_contracts import card_context
from delayu.services.irgig_work import (
    accept_package,
    advance_contract,
    case_bundle,
    escalate_agency,
    record_agency_answer,
    record_event,
)


class ArchCaseView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    module_code = "A02"
    template_name = "arch/contract.html"
    page_title = "Дело КРТ"

    def post(self, request, *args, **kwargs):
        contract = get_object_or_404(_contracts(self.get_subsystem()), pk=kwargs["pk"])
        actor = request.user.get_full_name() or request.user.username
        action = request.POST.get("action") or ""
        try:
            if action == "advance":
                advance_contract(contract, actor=actor, comment=request.POST.get("comment") or "")
                messages.success(request, "Шаг изменён")
            elif action == "note":
                note = get_object_or_404(IrgigNote, subsystem=contract.subsystem, pk=request.POST.get("note"))
                note.typical = (request.POST.get("typical") or "")[:255]
                note.individual = (request.POST.get("individual") or "")[:255]
                note.norms = (request.POST.get("norms") or "")[:255]
                note.accepted = request.POST.get("accepted") == "1"
                note.save(update_fields=["typical", "individual", "norms", "accepted"])
                record_event(contract.subsystem, contract.number, actor, "Записка сохранена", "черновик" if not note.accepted else "принята")
                messages.success(request, "Записка сохранена" if note.accepted else "Черновик записки сохранён")
            elif action == "escalate":
                row = get_object_or_404(IrgigAgencyRequest, subsystem=contract.subsystem, pk=request.POST.get("agency"))
                escalate_agency(row, actor=actor)
                messages.success(request, "Запрос ушёл в эскалацию")
            elif action == "answer":
                row = get_object_or_404(IrgigAgencyRequest, subsystem=contract.subsystem, pk=request.POST.get("agency"))
                record_agency_answer(row, actor=actor, position=request.POST.get("position") or "")
                messages.success(request, "Позиция записана в дело и может войти в свод")
            elif action == "accept":
                row = get_object_or_404(IrgigMuniPackage, subsystem=contract.subsystem, pk=request.POST.get("package"))
                accept_package(row, actor=actor)
                messages.success(request, "Пакет принят")
            elif action == "group":
                group, _created = IrgigWorkGroup.objects.get_or_create(
                    subsystem=contract.subsystem, case_number=contract.number
                )
                group.agenda = (request.POST.get("agenda") or "")[:255]
                group.protocol = (request.POST.get("protocol") or "")[:255]
                group.remark = (request.POST.get("remark") or "")[:255]
                group.remark_closed = request.POST.get("remark_closed") == "1"
                group.save()
                record_event(contract.subsystem, contract.number, actor, "Рабочая группа обновлена", group.protocol or group.agenda)
                messages.success(request, "Рабочая группа сохранена")
            else:
                messages.error(request, "Неизвестное действие")
        except ValueError as exc:
            messages.error(request, str(exc))
        tab = request.POST.get("tab") or "overview"
        return redirect(reverse("arch-contract", args=[contract.pk]) + f"?tab={tab}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = get_object_or_404(_contracts(self.get_subsystem()), pk=kwargs["pk"])
        ctx["contract"] = contract
        ctx["card"] = card_context(contract)
        ctx["bundle"] = case_bundle(contract)
        ctx["tab"] = self.request.GET.get("tab") or "overview"
        ctx["tab_links"] = (
            ("overview", "Обзор"),
            ("note", "Записка"),
            ("agencies", "Ведомства"),
            ("muni", "Муниципалитет"),
            ("exchanges", "Обмены"),
            ("papers", "Документы 13.1"),
            ("group", "Группа"),
            ("journal", "Журнал"),
        )
        ctx["page_title"] = contract.number
        return ctx

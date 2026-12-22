"""Экраны АИС УЖВ: договоры."""

from collections import defaultdict

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.db.models import Count, F, Q
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from datetime import date

from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import (
    HousingContractForm,
    HousingContractAttachmentForm,
    HousingContractConsentForm,
    PrivatizationJournalLinksForm,
)
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import (
    HousingContract,
    HousingContractAttachment,
    HousingContractConsent,
    HousingContractVisit,
    PrivatizationFamilyMember,
    PrivatizationServiceParticipant,
)
from delayu.services.access import get_membership_or_403, user_can
from delayu.services.uzhv import next_contract_number
from delayu.services.uzhv_roles import role_hides_privatization
from delayu.uzhv.lookup import premise_landmarks, premise_q
from delayu.services.uzhv_journal import (
    apply_journal,
    area_initial,
    clerk_brief,
    package_groups,
    package_lines,
    address_choices,
    address_for,
    new_people,
    premise_snapshot,
    suggest_universal_number,
    universal_from,
)
from delayu.services.uzhv_reception import preview_reception_number, remember_reception
from delayu.services.uzhv_privatization_family import (
    add_family_member,
    as_birth_date,
    family_rows,
    remove_family_member,
    set_participants,
)
from delayu.services.uzhv_contract_process import SUCCESSOR_OF, is_application, link_gaps, link_unambiguous
from delayu.services.uzhv_contracts import save_housing_contract
from delayu.services.uzhv_documents import render_consent_document, text_to_docx_bytes
from delayu.services.uzhv_import import import_contracts_xlsx
from delayu.services.uzhv_mfc_registry import (
    case_tone,
    mfc_directory,
    office_choices,
    ru_noun,
    registry_docx,
    registry_rows,
    result_text,
)
from delayu.uzhv.base import UzhvSubsystemMixin, _can


def _privatization_hidden(request) -> bool:
    """Роль, у которой в управлении ролями скрыты договоры приватизации."""
    membership = get_membership_or_403(request)
    return role_hides_privatization(membership.role)


class UzhvContractModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        contract = get_object_or_404(
            HousingContract.objects.select_related(
                "citizen", "premise", "premise__building", "predecessor"
            )
            .prefetch_related("consents"),
            pk=pk,
            subsystem=sub,
        )
        return render(
            request,
            "platform/uzhv/_contract_modal.html",
            {
                "contract": contract,
                "consents": list(contract.consents.order_by("-registered_at")[:5]),
                "can_change": _can(request.user, "change"),
                "family_rows": family_rows(contract) if contract.contract_type == "privatization" else [],
            },
        )

class UzhvContractVisitsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/contract_visits.html"
    page_title = "Обращения за договорами"
    context_object_name = "visits"
    paginate_by = 50

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = HousingContractVisit.objects.filter(subsystem=sub)
        q = (self.request.GET.get("q") or "").strip()
        address = (self.request.GET.get("address") or "").strip()
        executor = (self.request.GET.get("executor") or "").strip()
        result = (self.request.GET.get("result") or "").strip()
        requisites = (self.request.GET.get("requisites") or "").strip()
        kind = (self.request.GET.get("kind") or "").strip()
        if q:
            qs = qs.filter(applicant_name__icontains=q)
        if address:
            words = premise_landmarks(address) or [address]
            for word in words:
                qs = qs.filter(address__icontains=word)
        if executor:
            qs = qs.filter(executor__icontains=executor)
        if result:
            qs = qs.filter(result__icontains=result)
        if requisites:
            qs = qs.filter(requisites__icontains=requisites)
        if kind:
            qs = qs.filter(kind=kind)
        date_from = self.request.GET.get("date_from") or ""
        date_to = self.request.GET.get("date_to") or ""
        if date_from:
            qs = qs.filter(visited_on__gte=date_from)
        if date_to:
            qs = qs.filter(visited_on__lte=date_to)
        return qs

    def get(self, request, *args, **kwargs):
        if (request.GET.get("fmt") or "").lower() == "xlsx":
            from delayu.services.uzhv_export import rows_to_xlsx_bytes

            rows = [["Дата", "Заявитель", "Адрес", "Исполнитель", "Результат", "Реквизиты"]]
            for visit in self.get_queryset()[:2000]:
                rows.append([
                    visit.visited_on.strftime("%d.%m.%Y") if visit.visited_on else "",
                    visit.applicant_name,
                    visit.address,
                    visit.executor,
                    visit.result,
                    visit.requisites,
                ])
            payload = rows_to_xlsx_bytes(rows, sheet_title="Посетители")
            response = HttpResponse(
                payload,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            response["Content-Disposition"] = 'attachment; filename="zhurnal-posetiteley.xlsx"'
            return response
        if (request.GET.get("fmt") or "").lower() == "docx":
            from delayu.services.uzhv_plain_doc import docx_response, registry_docx

            rows = []
            for visit in self.get_queryset()[:2000]:
                when = visit.visited_on.strftime("%d.%m.%Y") if visit.visited_on else "—"
                executor = visit.executor or "—"
                if visit.notes:
                    executor = f"{executor}. {visit.notes[:80]}"
                rows.append((
                    when,
                    visit.applicant_name or "—",
                    visit.address or "—",
                    visit.get_kind_display(),
                    visit.result or "—",
                    visit.requisites or visit.basis or "—",
                    executor,
                ))
            return docx_response(
                registry_docx(
                    "Обращения за договорами",
                    ("Дата", "Заявитель", "Адрес", "Журнал", "Результат", "Реквизиты", "Исполнитель"),
                    rows,
                ),
                "obrashcheniya",
            )
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["kind_choices"] = HousingContractVisit.Kind.choices
        ctx["filters"] = {
            key: self.request.GET.get(key, "")
            for key in ("q", "address", "executor", "result", "requisites", "kind", "date_from", "date_to")
        }
        ctx["print_mode"] = self.request.GET.get("print") == "1"
        earlier = {}
        for visit in ctx.get("visits") or []:
            if not visit.address or not visit.visited_on:
                continue
            previous = (
                HousingContractVisit.objects.filter(
                    subsystem_id=visit.subsystem_id,
                    address=visit.address,
                    visited_on__lt=visit.visited_on,
                )
                .order_by("-visited_on")
                .first()
            )
            if previous:
                visit.previous_visit = previous
        return ctx


def _mfc_export(subsystem, rows, transfer_on, fmt: str, signer: str = "", office_names=None):
    from delayu.services.uzhv_mfc_registry import registry_file

    payload, content_type, ext = registry_file(
        rows, transfer_on, subsystem, fmt, signer=signer, office_names=office_names
    )
    response = HttpResponse(payload, content_type=content_type)
    response["Content-Disposition"] = (
        f'attachment; filename="reestr-mfc-{transfer_on:%Y-%m-%d}.{ext}"'
    )
    return response


class UzhvMfcRegistryView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/mfc_registry.html"
    page_title = "Реестр в МФЦ"

    def get(self, request, *args, **kwargs):
        sub = self.get_subsystem()
        directory = mfc_directory(sub)
        allowed = set(directory.values.filter(is_active=True).values_list("code", flat=True))
        offices = {code for code in request.GET.getlist("office") if code in allowed}
        raw_date = (request.GET.get("date") or "").strip()
        try:
            transfer_on = date.fromisoformat(raw_date) if raw_date else timezone.now().date()
        except ValueError:
            transfer_on = timezone.now().date()
        today = timezone.now().date()
        rows = registry_rows(sub, offices, today=today) if offices else []
        choices = office_choices(sub, today)
        office_names = {
            office.code: (office.name if office.name and office.name != office.code else f"МФЦ {office.code}")
            for office, _count, _tones, _word in choices
            if office.code in offices
        }
        for row in rows:
            row["office_name"] = office_names.get(row["office"], f"МФЦ {row['office']}")
        export_fmt = (request.GET.get("fmt") or "").lower()
        if export_fmt in {"docx", "pdf", "xlsx", "txt"} and offices:
            signer = (request.user.get_full_name() or request.user.username or "").strip()
            return _mfc_export(sub, rows, transfer_on, export_fmt, signer=signer, office_names=office_names)
        context = self.get_context_data(**kwargs)
        context.update({
            "offices": choices,
            "mfc_classifier": directory if user_can(request.user, "M73", "view") else None,
            "selected": offices,
            "transfer_on": transfer_on,
            "today": today,
            "rows": rows[:100],
            "row_count": len(rows),
            "page_card_class": "uzhv-mfc-page",
            "desk": {
                "offices": len(choices),
                "busy": sum(1 for _office, count, _tones, _word in choices if count),
                "packets": sum(count for _office, count, _tones, _word in choices),
                "danger": sum(tones["danger"] for _office, _count, tones, _word in choices),
                "warning": sum(tones["warning"] for _office, _count, tones, _word in choices),
            },
            "packet_word": ru_noun(len(rows), "пакет", "пакета", "пакетов"),
            "receipt": {
                "offices": len(offices),
                "office_word": ru_noun(len(offices), "отделение", "отделения", "отделений"),
                "danger": sum(1 for row in rows if row["tone"] == "danger"),
                "warning": sum(1 for row in rows if row["tone"] == "warning"),
                "calm": sum(1 for row in rows if not row["tone"]),
                "danger_word": ru_noun(
                    sum(1 for row in rows if row["tone"] == "danger"),
                    "красный", "красных", "красных",
                ),
                "warning_word": ru_noun(
                    sum(1 for row in rows if row["tone"] == "warning"),
                    "жёлтый", "жёлтых", "жёлтых",
                ),
            } if offices else None,
        })
        return self.render_to_response(context)


class UzhvContractsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/contracts_list.html"
    page_title = "Договоры"
    context_object_name = "contracts"
    paginate_by = 25

    def get_queryset(self):
        from delayu.services.uzhv_contract_desk import (
            annotate_contract_files,
            apply_contract_filters,
            ensure_contract_desk_storage,
            queue_contract_notices,
            scope_contract_queryset,
        )

        ensure_contract_desk_storage()
        sub = self.get_subsystem()
        queue_contract_notices(sub)
        qs = annotate_contract_files(
            HousingContract.objects.filter(subsystem=sub).select_related(
                "citizen", "premise", "premise__building", "executor"
            ).prefetch_related("attachments")
        )
        qs = scope_contract_queryset(qs, self.request.user, sub)
        if _privatization_hidden(self.request):
            qs = qs.exclude(contract_type=HousingContract.ContractType.PRIVATIZATION)
        q = (self.request.GET.get("q") or "").strip()
        number = (self.request.GET.get("number") or "").strip()
        fio = (self.request.GET.get("fio") or "").strip()
        address = (self.request.GET.get("address") or "").strip()
        contract_type = (self.request.GET.get("type") or "").strip()
        date_from = (self.request.GET.get("date_from") or "").strip()
        date_to = (self.request.GET.get("date_to") or "").strip()
        person = (
            Q(citizen__last_name__icontains=fio)
            | Q(citizen__first_name__icontains=fio)
            | Q(citizen__middle_name__icontains=fio)
            | Q(premise__privatization_family__last_name__icontains=fio)
            | Q(premise__privatization_family__first_name__icontains=fio)
            | Q(premise__privatization_family__middle_name__icontains=fio)
        ) if fio else Q()
        if q:
            qs = qs.filter(
                Q(contract_number__icontains=q)
                | Q(incoming_number__icontains=q)
                | Q(mfc_number__icontains=q)
                | Q(citizen__last_name__icontains=q)
                | Q(citizen__first_name__icontains=q)
                | Q(citizen__middle_name__icontains=q)
                | premise_q(q, "premise__building__address", "premise__number")
                | Q(premise__privatization_family__last_name__icontains=q)
                | Q(premise__privatization_family__first_name__icontains=q)
                | Q(premise__privatization_family__middle_name__icontains=q)
            )
        if number:
            qs = qs.filter(contract_number__icontains=number)
        if fio:
            qs = qs.filter(person)
        if address:
            qs = qs.filter(premise_q(address, "premise__building__address", "premise__number"))
        if contract_type in dict(HousingContract.ContractType.choices):
            qs = qs.filter(contract_type=contract_type)
        if date_from:
            qs = qs.filter(signed_at__gte=date_from)
        if date_to:
            qs = qs.filter(signed_at__lte=date_to)
        active = self.request.GET.get("active")
        if active == "1":
            qs = qs.filter(is_active=True)
        elif active == "0":
            qs = qs.filter(is_active=False)
        if self.request.GET.get("no_premise") == "1":
            qs = qs.filter(premise__isnull=True)
        if self.request.GET.get("no_link") == "1":
            qs = qs.filter(
                predecessor__isnull=True,
                contract_type__in=[
                    HousingContract.ContractType.SOCIAL,
                    HousingContract.ContractType.PRIVATIZATION,
                ],
            )
        qs = apply_contract_filters(qs, self.request.GET)
        if q or fio:
            qs = qs.distinct()
        return qs.order_by("-signed_at")

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_contract_desk import missing_contract_numbers, tone_counts

        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["bulk_enabled"] = True
        ctx["bulk_entity"] = "contracts"
        ctx["bulk_status_choices"] = []
        ctx["bulk_allow_close"] = True
        types = HousingContract.ContractType.choices
        if _privatization_hidden(self.request):
            types = [
                item for item in types
                if item[0] != HousingContract.ContractType.PRIVATIZATION
            ]
        ctx["contract_types"] = types
        ctx["status_choices"] = HousingContract.ApplicationStatus.choices
        filter_keys = (
            "q", "number", "fio", "address", "type", "active", "date_from", "date_to",
            "status", "tone", "received_from", "received_to", "execution_from", "execution_to",
            "incomplete", "no_premise", "no_link",
        )
        ctx["filters"] = {key: self.request.GET.get(key, "") for key in filter_keys}
        ctx["filter_active"] = ctx["filters"]["active"]
        ctx["extended_open"] = any(
            ctx["filters"][key]
            for key in (
                "number", "fio", "address", "type", "date_from", "date_to",
                "status", "tone", "received_from", "received_to", "execution_from", "execution_to",
                "incomplete", "no_premise", "no_link",
            )
        )
        today = timezone.now().date()
        sub = self.get_subsystem()
        counts = tone_counts(self.get_queryset(), today)
        ctx["tone_counts"] = counts
        ctx["number_gaps"] = missing_contract_numbers(sub)
        ctx["number_year"] = today.year
        for contract in ctx.get("contracts") or []:
            contract.deadline_tone = case_tone(contract, today)
            contract.packet_gap = (
                contract.application_status == HousingContract.ApplicationStatus.CONTRACT
                and (not contract.contract_requisites or not contract.has_pdf)
            )
            contract.pdf_url = ""
            for item in contract.attachments.all():
                if str(item.file).lower().endswith(".pdf"):
                    contract.pdf_url = item.file.url
                    break
        return ctx

class UzhvContractCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_form.html"
    page_title = "Новый договор"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        ctx["form"] = kwargs.get(
            "form",
            HousingContractForm(
                subsystem=sub,
                hide_privatization=_privatization_hidden(self.request),
                actor=self.request.user,
                initial={
                    "contract_number": next_contract_number(sub),
                    "signed_at": timezone.now().date(),
                    "is_active": True,
                },
            ),
        )
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = HousingContractForm(
            request.POST,
            subsystem=sub,
            hide_privatization=_privatization_hidden(self.request),
            actor=request.user,
        )
        if form.is_valid():
            if form.review_warning:
                messages.warning(request, form.review_warning)
            obj = form.save(commit=False)
            obj.subsystem = sub
            save_housing_contract(obj)
            from delayu.services.uzhv_contract_desk import record_contract_event

            _save_contract_files(obj, request)
            record_contract_event(obj, request.user, "Договор создан")
            messages.success(request, f"Договор {obj.contract_number} создан")
            return redirect("uzhv-contracts")
        return self.render_to_response(self.get_context_data(form=form))


def _save_contract_files(contract, request):
    for upload in request.FILES.getlist("files"):
        if not upload:
            continue
        HousingContractAttachment.objects.create(
            contract=contract,
            title=(upload.name or "Файл")[:255],
            doc_kind=HousingContractAttachment.DocKind.BASIS,
            file=upload,
            uploaded_by=request.user,
        )


def _save_privatization_files(contract, request):
    for upload in request.FILES.getlist("file"):
        if not upload:
            continue
        HousingContractAttachment.objects.create(
            contract=contract,
            title=(upload.name or "Файл")[:255],
            doc_kind=HousingContractAttachment.DocKind.OTHER,
            file=upload,
            uploaded_by=request.user,
        )


class UzhvContractCitizenCreateView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Новый гражданин из карточки договора, если в реестре его ещё нет."""

    required_action = "create"

    def post(self, request):
        last = (request.POST.get("last_name") or "").strip()
        first = (request.POST.get("first_name") or "").strip()
        middle = (request.POST.get("middle_name") or "").strip()
        if not last or not first:
            return JsonResponse({"ok": False, "error": "Укажите фамилию и имя."}, status=400)
        from delayu.models_uzhv import HousingCitizen

        subsystem = self.get_subsystem()
        existing = HousingCitizen.objects.filter(
            subsystem=subsystem,
            last_name__iexact=last,
            first_name__iexact=first,
            middle_name__iexact=middle,
        ).first()
        if existing is not None:
            return JsonResponse(
                {
                    "ok": True,
                    "id": existing.pk,
                    "text": existing.full_name,
                    "created": False,
                    "note": "Такой гражданин уже есть в реестре. Он выбран в заявлении.",
                }
            )
        citizen = HousingCitizen(
            subsystem=subsystem,
            last_name=last[:128],
            first_name=first[:128],
            middle_name=middle[:128],
            phone=(request.POST.get("phone") or "").strip()[:32],
            snils=(request.POST.get("snils") or "").strip()[:14],
        )
        citizen.save()
        return JsonResponse(
            {
                "ok": True,
                "id": citizen.pk,
                "text": citizen.full_name,
                "created": True,
                "note": "Гражданин добавлен в реестр и выбран в заявлении.",
            }
        )

class UzhvContractUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_form.html"
    required_action = "change"

    def get(self, request, *args, **kwargs):
        contract = get_object_or_404(
            HousingContract, pk=kwargs["pk"], subsystem=self.get_subsystem()
        )
        if is_application(contract):
            return redirect("uzhv-privatization-card", pk=contract.pk)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        contract = get_object_or_404(HousingContract, pk=self.kwargs["pk"], subsystem=sub)
        ctx["contract"] = contract
        ctx["page_title"] = f"Договор {contract.contract_number}"
        ctx["form"] = HousingContractForm(
            instance=contract, subsystem=sub, hide_privatization=_privatization_hidden(self.request)
        )
        ctx["family_rows"] = (
            family_rows(contract) if contract.contract_type == "privatization" else []
        )
        ctx["attachments"] = contract.attachments.all()
        from delayu.services.uzhv_contract_desk import premise_chain, room_suggestions

        ctx["contract_chain"] = premise_chain(contract)
        ctx["contract_events"] = contract.events.select_related("user")[:12]
        ctx["basis_files"] = contract.attachments.filter(doc_kind=HousingContractAttachment.DocKind.BASIS)
        ctx["room_suggestions"] = room_suggestions(contract) if contract.contract_type == "privatization" else []
        ctx["can_continue"] = contract.contract_type in {"orphan", "social"} and contract.premise_id
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        contract = get_object_or_404(HousingContract, pk=pk, subsystem=sub)
        action = request.POST.get("action")
        if action in {"add_family", "remove_family", "save_participants"}:
            return self._save_family(request, contract, action)
        if action == "add_pdf":
            upload = request.FILES.get("file")
            if not upload or not upload.name.lower().endswith(".pdf"):
                messages.error(request, "К заявлению прикладывается файл PDF.")
            else:
                HousingContractAttachment.objects.create(
                    contract=contract,
                    title=upload.name[:255],
                    doc_kind=HousingContractAttachment.DocKind.CONTRACT,
                    file=upload,
                    uploaded_by=request.user,
                )
                messages.success(request, "PDF приложен к заявлению.")
                if contract.application_status == HousingContract.ApplicationStatus.CONTRACT:
                    from delayu.services.uzhv_fund_hub import receive_privatization_result

                    receive_privatization_result(contract)
            return redirect("uzhv-contract-edit", pk=contract.pk)
        if action == "delete_pdf":
            aid = request.POST.get("attachment_id")
            if aid and aid.isdigit():
                HousingContractAttachment.objects.filter(pk=int(aid), contract=contract).delete()
                messages.success(request, "Файл удалён.")
            return redirect("uzhv-contract-edit", pk=contract.pk)
        if action == "add_basis":
            upload = request.FILES.get("file")
            if not upload:
                messages.error(request, "Выберите файл основания.")
            else:
                HousingContractAttachment.objects.create(
                    contract=contract,
                    title=(upload.name or "Основание")[:255],
                    doc_kind=HousingContractAttachment.DocKind.BASIS,
                    file=upload,
                    uploaded_by=request.user,
                )
                messages.success(request, "Скан основания приложен.")
            return redirect("uzhv-contract-edit", pk=contract.pk)
        if action == "continue":
            return self._continue_contract(request, contract)
        old_premise = contract.premise_id
        from delayu.services.uzhv_contract_desk import record_contract_changes, snapshot_contract

        before = snapshot_contract(contract)
        form = HousingContractForm(
            request.POST,
            instance=contract,
            subsystem=sub,
            hide_privatization=_privatization_hidden(request),
        )
        if form.is_valid():
            if form.review_warning:
                messages.warning(request, form.review_warning)
            obj = form.save(commit=False)
            save_housing_contract(obj, old_premise_id=old_premise)
            record_contract_changes(obj, before, request.user)
            messages.success(request, "Договор сохранён")
            return redirect("uzhv-contracts")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "contract": contract}
        )

    def _save_family(self, request, contract, action):
        if contract.contract_type != "privatization":
            messages.error(request, "Семья ведётся только в карточке приватизации.")
            return redirect("uzhv-contract-edit", pk=contract.pk)
        try:
            if action == "add_family":
                add_family_member(
                    contract,
                    last_name=request.POST.get("last_name", ""),
                    first_name=request.POST.get("first_name", ""),
                    middle_name=request.POST.get("middle_name", ""),
                    birth_date=as_birth_date(request.POST.get("birth_date")),
                )
                messages.success(request, "Человек добавлен в семью адреса.")
            elif action == "remove_family":
                remove_family_member(contract, request.POST.get("member_id"))
                messages.success(request, "Человек убран из семьи адреса.")
            else:
                set_participants(contract, request.POST.getlist("participant"))
                messages.success(request, "Состав услуги сохранён.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("uzhv-contract-edit", pk=contract.pk)

    def _continue_contract(self, request, contract):
        from django.db import transaction

        from delayu.services.uzhv_contract_desk import record_contract_event

        nxt = {
            HousingContract.ContractType.ORPHAN: HousingContract.ContractType.SOCIAL,
            HousingContract.ContractType.SOCIAL: HousingContract.ContractType.PRIVATIZATION,
        }.get(contract.contract_type)
        if not nxt or not contract.premise_id:
            messages.error(request, "Так можно продолжить только договор детей-сирот или социальный найм с помещением.")
            return redirect("uzhv-contract-edit", pk=contract.pk)
        with transaction.atomic():
            created = HousingContract(
                subsystem=contract.subsystem,
                contract_number=next_contract_number(contract.subsystem),
                contract_type=nxt,
                citizen=contract.citizen,
                premise=contract.premise,
                predecessor=contract,
                signed_at=timezone.now().date(),
                is_active=True,
                basis=contract.basis or HousingContract.BasisKind.DECREE,
                basis_details=contract.basis_details if contract.basis == HousingContract.BasisKind.DECREE else "",
                executor=request.user,
            )
            if nxt == HousingContract.ContractType.PRIVATIZATION:
                created.application_status = HousingContract.ApplicationStatus.REVIEW
                created.received_on = timezone.now().date()
            save_housing_contract(created)
            record_contract_event(
                created,
                request.user,
                f"Продолжение договора {contract.contract_number}, люди и помещение те же",
            )
        messages.success(request, f"Создан договор {created.contract_number}.")
        if nxt == HousingContract.ContractType.PRIVATIZATION:
            return redirect("uzhv-privatization-card", pk=created.pk)
        return redirect("uzhv-contract-edit", pk=created.pk)


class UzhvContractSheetView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_sheet.html"

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_contract_desk import applicants_with_birth

        ctx = super().get_context_data(**kwargs)
        contract = get_object_or_404(
            HousingContract.objects.select_related("citizen", "premise", "premise__building"),
            pk=self.kwargs["pk"],
            subsystem=self.get_subsystem(),
        )
        ctx["contract"] = contract
        ctx["page_title"] = f"Заявление {contract.contract_number}"
        ctx["applicants"] = applicants_with_birth(contract)
        ctx["sheets"] = [contract]
        return ctx

    def get(self, request, *args, **kwargs):
        from delayu.services.uzhv_plain_doc import docx_response, sheets_docx

        ctx = self.get_context_data(**kwargs)
        contract = ctx["contract"]
        payload = sheets_docx([{"contract": contract, "people": ctx["applicants"]}])
        return docx_response(payload, f"zayavlenie-{contract.contract_number}")


class UzhvContractPacketView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_sheet.html"

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_contract_desk import applicants_with_birth

        ctx = super().get_context_data(**kwargs)
        raw = (self.request.GET.get("ids") or "").split(",")
        ids = [int(item) for item in raw if item.isdigit()]
        contracts = list(
            HousingContract.objects.filter(subsystem=self.get_subsystem(), pk__in=ids).select_related(
                "citizen", "premise", "premise__building"
            )
        )
        for contract in contracts:
            contract.applicant_rows = applicants_with_birth(contract)
        ctx["page_title"] = "Пакет заявлений"
        ctx["sheets"] = contracts
        ctx["packet"] = True
        return ctx

    def get(self, request, *args, **kwargs):
        from delayu.services.uzhv_plain_doc import docx_response, sheets_docx

        ctx = self.get_context_data(**kwargs)
        sheets = [{"contract": item, "people": item.applicant_rows} for item in ctx["sheets"]]
        return docx_response(sheets_docx(sheets), "zayavleniya")


class UzhvContractYearView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_year.html"

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_contract_desk import year_registry

        ctx = super().get_context_data(**kwargs)
        today = timezone.now().date()
        raw = (self.request.GET.get("year") or "").strip()
        year = int(raw) if raw.isdigit() else today.year
        ctx["year"] = year
        ctx["page_title"] = f"Реестр договоров за {year}"
        ctx["contracts"] = year_registry(self.get_subsystem(), year)[:500]
        return ctx

    def get(self, request, *args, **kwargs):
        if (request.GET.get("fmt") or "").lower() != "docx":
            return super().get(request, *args, **kwargs)
        from delayu.services.uzhv_plain_doc import docx_response, registry_docx

        ctx = self.get_context_data(**kwargs)
        rows = []
        for contract in ctx["contracts"]:
            executor = "—"
            if contract.executor_id:
                person = contract.executor
                executor = " ".join(
                    part for part in (person.last_name, person.first_name) if part
                ).strip() or person.username
            rows.append((
                contract.signed_at.strftime("%d.%m.%Y") if contract.signed_at else "—",
                contract.contract_number,
                contract.get_contract_type_display(),
                contract.citizen.full_name,
                str(contract.premise) if contract.premise_id else "—",
                executor,
            ))
        return docx_response(
            registry_docx(
                f"Реестр договоров за {ctx['year']}",
                ("Дата", "Номер", "Вид", "Гражданин", "Адрес", "Исполнитель"),
                rows,
            ),
            f"reestr-{ctx['year']}",
        )


class UzhvContractCalendarView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_calendar.html"

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_contract_desk import calendar_rows

        ctx = super().get_context_data(**kwargs)
        today = timezone.now().date()
        raw_year = (self.request.GET.get("year") or "").strip()
        raw_month = (self.request.GET.get("month") or "").strip()
        year = int(raw_year) if raw_year.isdigit() else today.year
        month = int(raw_month) if raw_month.isdigit() and 1 <= int(raw_month) <= 12 else today.month
        grouped = calendar_rows(self.get_subsystem(), year, month, self.request.user)
        ctx["page_title"] = "Календарь исполнения заявлений"
        ctx["year"] = year
        ctx["month"] = month
        ctx["days"] = [{"date": day, "contracts": grouped[day]} for day in sorted(grouped)]
        return ctx


class UzhvContractConsentsView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_consents.html"
    required_action = "change"

    def _contract(self):
        sub = self.get_subsystem()
        return get_object_or_404(
            HousingContract.objects.select_related("citizen", "premise", "premise__building"),
            pk=self.kwargs["pk"],
            subsystem=sub,
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self._contract()
        ctx["contract"] = contract
        ctx["page_title"] = f"Согласия — {contract.contract_number}"
        ctx["consents"] = contract.consents.select_related("created_by").order_by("-registered_at")
        ctx["attachments"] = contract.attachments.select_related("uploaded_by").order_by("-uploaded_at")
        ctx["consent_form"] = kwargs.get("consent_form", HousingContractConsentForm())
        ctx["attachment_form"] = kwargs.get("attachment_form", HousingContractAttachmentForm())
        ctx["consent_type_choices"] = HousingContractConsent.ConsentType.choices
        return ctx

    def post(self, request, pk):
        contract = self._contract()
        action = request.POST.get("action", "add_consent")

        if action == "delete_consent":
            cid = request.POST.get("consent_id")
            if cid and cid.isdigit():
                HousingContractConsent.objects.filter(pk=int(cid), contract=contract).delete()
                messages.success(request, "Запись удалена")
            return redirect("uzhv-contract-consents", pk=pk)

        if action == "delete_attachment":
            aid = request.POST.get("attachment_id")
            if aid and aid.isdigit():
                HousingContractAttachment.objects.filter(pk=int(aid), contract=contract).delete()
                messages.success(request, "Вложение удалено")
            return redirect("uzhv-contract-consents", pk=pk)

        if action == "add_attachment":
            form = HousingContractAttachmentForm(request.POST, request.FILES)
            if form.is_valid():
                att = form.save(commit=False)
                att.contract = contract
                att.uploaded_by = request.user
                att.save()
                messages.success(request, "Вложение загружено")
                return redirect("uzhv-contract-consents", pk=pk)
            return self.render_to_response(self.get_context_data(attachment_form=form))

        form = HousingContractConsentForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.contract = contract
            obj.created_by = request.user
            obj.save()
            messages.success(request, "Согласие зарегистрировано")
            return redirect("uzhv-contract-consents", pk=pk)
        return self.render_to_response(self.get_context_data(consent_form=form))

class UzhvContractConsentDocumentView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "view"

    def get(self, request, pk, consent_pk):
        sub = self.get_subsystem()
        consent = get_object_or_404(
            HousingContractConsent.objects.select_related("contract"),
            pk=consent_pk,
            contract_id=pk,
            contract__subsystem=sub,
        )
        from delayu.services.uzhv_documents import (
            CONSENT_TEMPLATE_CODES,
            build_contract_document_context,
            get_uzhv_print_template,
            http_print_response,
        )

        fmt = (request.GET.get("format") or request.GET.get("fmt") or "").lower()
        try:
            title, text = render_consent_document(consent)
        except KeyError:
            from django.http import Http404

            raise Http404("Шаблон не найден") from None
        code = CONSENT_TEMPLATE_CODES.get(consent.consent_type, "")
        tpl = get_uzhv_print_template(sub, code) if code else None
        return http_print_response(
            tpl,
            title,
            text,
            build_contract_document_context(consent.contract, consent),
            f"consent-{consent.pk}",
            fmt,
        )

class UzhvContractImportView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_import.html"
    page_title = "Импорт договоров"
    required_action = "create"

    def post(self, request):
        sub = self.get_subsystem()
        f = request.FILES.get("file")
        if not f:
            messages.error(request, "Выберите файл xlsx")
            return redirect("uzhv-contract-import")
        result = import_contracts_xlsx(sub, f)
        if result.errors:
            for e in result.errors:
                messages.error(request, e)
        else:
            messages.success(
                request,
                f"Импорт завершён: создано {result.created}, пропущено/обновлено {result.skipped}",
            )
        return redirect("uzhv-contracts")

class UzhvPrivatizationListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/privatization_list.html"
    page_title = "Заявления на приватизацию"
    context_object_name = "contracts"
    paginate_by = 25

    def get_queryset(self):
        from delayu.services.uzhv_contract_desk import ensure_contract_desk_storage

        ensure_contract_desk_storage()
        sub = self.get_subsystem()
        qs = (
            HousingContract.objects.filter(
                subsystem=sub,
                contract_type=HousingContract.ContractType.PRIVATIZATION,
            )
            .exclude(notes__startswith="dogovor1:")
            .select_related("citizen", "premise", "premise__building")
            .annotate(
                registered=Coalesce("received_on", "signed_at"),
                pdf_count=Count("attachments"),
            )
            .order_by(F("registered").desc(nulls_last=True), "-pk")
        )
        q = (self.request.GET.get("q") or "").strip()
        fio = (self.request.GET.get("fio") or "").strip()
        address = (self.request.GET.get("address") or "").strip()
        mfc = (self.request.GET.get("mfc") or "").strip()
        status = (self.request.GET.get("status") or "").strip()
        def person_q(text):
            return (
                Q(citizen__last_name__icontains=text)
                | Q(citizen__first_name__icontains=text)
                | Q(citizen__middle_name__icontains=text)
                | Q(premise__privatization_family__last_name__icontains=text)
                | Q(premise__privatization_family__first_name__icontains=text)
                | Q(premise__privatization_family__middle_name__icontains=text)
            )
        if q:
            qs = qs.filter(
                person_q(q)
                | Q(mfc_number__icontains=q)
                | Q(contract_number__icontains=q)
                | Q(incoming_number__icontains=q)
                | premise_q(q, "premise__building__address", "premise__number")
            )
        if fio:
            qs = qs.filter(person_q(fio))
        if address:
            qs = qs.filter(premise_q(address, "premise__building__address", "premise__number"))
        number = (self.request.GET.get("number") or "").strip()
        if number:
            qs = qs.filter(
                Q(universal_number__icontains=number)
                | Q(contract_number__icontains=number)
                | Q(delo_number__icontains=number)
            )
        if mfc:
            qs = qs.filter(Q(mfc_number__icontains=mfc) | Q(contract_number__icontains=mfc))
        if status in dict(HousingContract.ApplicationStatus.choices):
            qs = qs.filter(application_status=status)
        date_from = (self.request.GET.get("date_from") or "").strip()
        date_to = (self.request.GET.get("date_to") or "").strip()
        execution_from = (self.request.GET.get("execution_from") or "").strip()
        execution_to = (self.request.GET.get("execution_to") or "").strip()
        if date_from:
            qs = qs.filter(registered__gte=date_from)
        if date_to:
            qs = qs.filter(registered__lte=date_to)
        if execution_from:
            qs = qs.filter(execution_on__gte=execution_from)
        if execution_to:
            qs = qs.filter(execution_on__lte=execution_to)
        if q or fio:
            qs = qs.distinct()
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contracts = list(ctx.get("contracts") or [])
        premise_ids = [item.premise_id for item in contracts if item.premise_id]
        grouped = defaultdict(list)
        if premise_ids:
            for member in PrivatizationFamilyMember.objects.filter(premise_id__in=premise_ids):
                grouped[member.premise_id].append(member)
        chosen = defaultdict(list)
        contract_ids = [item.pk for item in contracts]
        if contract_ids:
            for row in PrivatizationServiceParticipant.objects.filter(
                contract_id__in=contract_ids
            ).select_related("member"):
                chosen[row.contract_id].append(row.member)
        today = timezone.now().date()
        for contract in contracts:
            contract.applicants = chosen.get(contract.pk) or grouped.get(contract.premise_id) or []
            contract.journal_number = universal_from(contract)
            contract.can_delete = "ugv:" not in (contract.notes or "") and _can(self.request.user, "delete")
            contract.deadline_tone = case_tone(contract, today)
            contract.result_label = contract.get_application_status_display() if contract.application_status else result_text(contract.notes)
        ctx["contracts"] = contracts
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["statuses"] = HousingContract.ApplicationStatus.choices
        ctx["filters"] = {
            key: self.request.GET.get(key, "")
            for key in (
                "q", "fio", "address", "mfc", "number", "status",
                "date_from", "date_to", "execution_from", "execution_to",
            )
        }
        return ctx


def _privatization_contract(view, pk):
    contract = get_object_or_404(
        HousingContract.objects.select_related(
            "citizen", "premise", "premise__building", "executor"
        ),
        pk=pk,
        subsystem=view.get_subsystem(),
    )
    if not is_application(contract):
        return None
    return contract


def _executor_name(contract) -> str:
    if not contract.executor_id:
        return ""
    person = contract.executor
    return " ".join(part for part in (person.last_name, person.first_name) if part).strip() or person.username


class UzhvPrivatizationMemoView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Памятка заявителю файлом Word. В СЭД ничего не отправляется."""

    required_action = "view"

    def get(self, request, pk):
        from delayu.services.uzhv_plain_doc import docx_response, saved_memo

        contract = _privatization_contract(self, pk)
        if contract is None:
            return redirect("uzhv-contract-edit", pk=pk)
        number = contract.universal_number or contract.contract_number
        return docx_response(saved_memo(contract), f"pamyatka-{number}")

    def post(self, request, pk):
        from types import SimpleNamespace

        from delayu.services.uzhv_journal import clerk_brief
        from delayu.services.uzhv_plain_doc import docx_response, memo_docx

        contract = _privatization_contract(self, pk)
        if contract is None:
            return redirect("uzhv-contract-edit", pk=pk)
        titles = request.POST.getlist("package_title")
        if not titles:
            return self.get(request, pk)
        chosen = set(request.POST.getlist("package_on"))
        lines = [
            SimpleNamespace(title=title, present=str(index) in chosen)
            for index, title in enumerate(titles)
        ]
        raw = (request.POST.get("execution") or "").strip()
        try:
            execution = date.fromisoformat(raw) if raw else None
        except ValueError:
            execution = contract.execution_on
        number = (request.POST.get("number") or "").strip() or (
            contract.universal_number or contract.contract_number
        )
        brief = clerk_brief(
            lines,
            number=number,
            execution=execution,
            executor=_executor_name(contract),
        )
        return docx_response(memo_docx(brief), f"pamyatka-{number}")


class UzhvPrivatizationPrintView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Заявление файлом Word, без меню сайта и без ссылок."""

    required_action = "view"

    def get(self, request, pk):
        from delayu.services.uzhv_journal import package_lines
        from delayu.services.uzhv_plain_doc import application_docx, docx_response
        from delayu.services.uzhv_privatization_family import family_rows

        contract = _privatization_contract(self, pk)
        if contract is None:
            return redirect("uzhv-contract-edit", pk=pk)
        number = contract.universal_number or contract.contract_number
        payload = application_docx(contract, family_rows(contract), package_lines(contract))
        return docx_response(payload, f"zayavlenie-{number}")


class UzhvPrivatizationViewCard(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    """Карточка заявления: только просмотр и печать, без полей формы."""

    template_name = "platform/uzhv/privatization_view.html"
    required_action = "view"

    def _ready(self):
        from delayu.services.uzhv_contract_desk import ensure_contract_desk_storage

        ensure_contract_desk_storage()
        return _privatization_contract(self, self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        if self._ready() is None:
            return redirect("uzhv-contract-edit", pk=kwargs["pk"])
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self._ready()
        ctx.update(_card_context(self.request, contract, self.get_subsystem()))
        number = ctx["values"]["universal_number"] or contract.contract_number
        ctx["page_title"] = f"Карточка {number}"
        ctx["autoprint"] = self.request.GET.get("print") == "1"
        return ctx


class UzhvPrivatizationCardView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/privatization_card.html"
    page_title = "Заявление на приватизацию"
    required_action = "view"

    def _contract(self):
        from delayu.services.uzhv_contract_desk import ensure_contract_desk_storage

        ensure_contract_desk_storage()
        contract = get_object_or_404(
            HousingContract.objects.select_related(
                "citizen", "premise", "premise__building", "executor"
            ),
            pk=self.kwargs["pk"],
            subsystem=self.get_subsystem(),
        )
        if not is_application(contract):
            return None
        return contract

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self._contract()
        ctx.update(_card_context(self.request, contract, self.get_subsystem()))
        ctx["form"] = kwargs.get("form") or PrivatizationJournalLinksForm(
            subsystem=self.get_subsystem(),
            initial={
                "citizen": contract.citizen_id,
                "premise": contract.premise_id,
            },
        )
        ctx["error"] = kwargs.get("error", "")
        _keep_posted(ctx["values"], kwargs.get("posted"))
        _keep_address(ctx.get("address"), kwargs.get("posted"))
        return ctx

    def get(self, request, *args, **kwargs):
        if self._contract() is None:
            return redirect("uzhv-contract-edit", pk=kwargs["pk"])
        return super().get(request, *args, **kwargs)

    def post(self, request, pk):
        contract = self._contract()
        if contract is None:
            return redirect("uzhv-contract-edit", pk=pk)
        action = request.POST.get("action")
        if action == "delete":
            if "ugv:" in (contract.notes or "") or not _can(request.user, "delete"):
                return redirect("uzhv-privatization-card", pk=pk)
            contract.delete()
            return redirect(reverse("uzhv-contract-privatization") + "?deleted=1")
        if not _can(request.user, "change"):
            return redirect("uzhv-privatization-card", pk=pk)
        remove_id = request.POST.get("remove_member")
        if remove_id:
            remove_family_member(contract, remove_id)
        if action == "remove_file":
            item = contract.attachments.filter(pk=request.POST.get("attachment_id") or 0).first()
            if item is not None:
                item.file.delete(save=False)
                item.delete()
            return redirect(reverse("uzhv-privatization-card", kwargs={"pk": pk}) + "#files")
        if action == "add_pdf":
            for upload in request.FILES.getlist("file"):
                if not upload:
                    continue
                HousingContractAttachment.objects.create(
                    contract=contract,
                    title=(upload.name or "Файл")[:255],
                    doc_kind=HousingContractAttachment.DocKind.OTHER,
                    file=upload,
                    uploaded_by=request.user,
                )
            return redirect(reverse("uzhv-privatization-card", kwargs={"pk": pk}) + "#files")
        form = PrivatizationJournalLinksForm(request.POST, subsystem=self.get_subsystem())
        if not form.is_valid():
            return self.render_to_response(
                self.get_context_data(
                    form=form, error="Выберите заявителя из справочника.", posted=request.POST
                )
            )
        contract.citizen = form.cleaned_data["citizen"]
        old_premise_id = contract.premise_id
        contract.premise = form.cleaned_data["premise"]
        try:
            apply_journal(
                contract,
                request.POST,
                require_number=True,
                old_premise_id=old_premise_id,
                reception=request.session.get("uzhv_reception_check"),
            )
        except ValueError as exc:
            return self.render_to_response(
                self.get_context_data(form=form, error=str(exc), posted=request.POST)
            )
        return _card_redirect(contract.pk, request.POST)


class UzhvPrivatizationCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/privatization_card.html"
    page_title = "Новое заявление на приватизацию"
    required_action = "create"

    def get_context_data(self, **kwargs):
        from datetime import timedelta

        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        draft = HousingContract(
            subsystem=self.get_subsystem(),
            contract_type=HousingContract.ContractType.PRIVATIZATION,
            received_on=today,
            signed_at=today,
            execution_on=today + timedelta(days=59),
            application_status=HousingContract.ApplicationStatus.REVIEW,
            universal_number=suggest_universal_number(self.get_subsystem(), today),
        )
        ctx.update(_card_context(self.request, draft, self.get_subsystem(), creating=True))
        ctx["form"] = kwargs.get("form") or PrivatizationJournalLinksForm(subsystem=self.get_subsystem())
        ctx["error"] = kwargs.get("error", "")
        ctx["creating"] = True
        _keep_posted(ctx["values"], kwargs.get("posted"))
        _keep_address(ctx.get("address"), kwargs.get("posted"))
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = PrivatizationJournalLinksForm(request.POST, subsystem=sub)
        if not form.is_valid():
            return self.render_to_response(
                self.get_context_data(
                    form=form, error="Выберите заявителя из справочника.", posted=request.POST
                )
            )
        contract = HousingContract(
            subsystem=sub,
            contract_number="черновик",
            contract_type=HousingContract.ContractType.PRIVATIZATION,
            citizen=form.cleaned_data["citizen"],
            premise=form.cleaned_data["premise"],
            signed_at=timezone.localdate(),
            is_active=False,
            basis=HousingContract.BasisKind.DECREE,
            executor=request.user,
        )
        try:
            apply_journal(
                contract,
                request.POST,
                require_number=True,
                reception=request.session.get("uzhv_reception_check"),
            )
        except ValueError as exc:
            return self.render_to_response(
                self.get_context_data(form=form, error=str(exc), posted=request.POST)
            )
        _save_privatization_files(contract, request)
        return _card_redirect(contract.pk, request.POST)


_RETURN_SECTIONS = {"registration", "address", "family", "package", "contract", "result", "files"}


def _card_redirect(pk, post):
    section = (post.get("return_to") or "").strip()
    url = reverse("uzhv-privatization-card", kwargs={"pk": pk}) + "?saved=1"
    if section in _RETURN_SECTIONS:
        url += "#" + section
    return redirect(url)


def _saumi_note(contract) -> str:
    if contract is None or not contract.pk:
        return ""
    if contract.application_status != HousingContract.ApplicationStatus.CONTRACT:
        return ""
    from delayu.models_uzhv import UzhvSaumiChange, UzhvSaumiLink

    link = None
    if contract.premise_id:
        link = UzhvSaumiLink.objects.filter(premise_id=contract.premise_id).first()
        if link is None:
            link = UzhvSaumiLink.objects.filter(building_id=contract.premise.building_id).first()
    if link is None:
        return "Помещение не связано с объектом САУМИ. Договор в очередь не поставлен."
    queued = UzhvSaumiChange.objects.filter(link=link, field_name="privatization_contract").exists()
    if queued:
        return "Договор поставлен в очередь для САУМИ по связанному объекту."
    return ""


def _history_items(qs):
    items = []
    for contract in qs[:8]:
        number = contract.universal_number or contract.contract_number
        when = contract.received_on or contract.signed_at
        if contract.contract_type == HousingContract.ContractType.PRIVATIZATION:
            url = reverse("uzhv-privatization-view", args=[contract.pk])
        else:
            url = reverse("uzhv-contract-edit", args=[contract.pk])
        items.append(
            {
                "number": number,
                "date": when.strftime("%d.%m.%Y") if when else "",
                "status": contract.get_application_status_display() or contract.get_contract_type_display(),
                "url": url,
            }
        )
    return items


class UzhvPrivatizationNumberView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Сразу показывает, свободен ли поправленный универсальный номер."""

    required_action = "view"

    def get(self, request):
        from datetime import datetime

        from delayu.services.uzhv_journal import number_taken, suggest_universal_number

        number = request.GET.get("number") or ""
        exclude = request.GET.get("exclude") or ""
        exclude_pk = int(exclude) if exclude.isdigit() else None
        raw_day = (request.GET.get("day") or "").strip()
        on = None
        if raw_day:
            try:
                on = datetime.strptime(raw_day[:10], "%Y-%m-%d").date()
            except ValueError:
                on = None
        suggested = suggest_universal_number(self.get_subsystem(), on) if on else ""
        taken = number_taken(self.get_subsystem(), number, exclude_pk)
        payload = {"ok": True, "free": not taken}
        if suggested:
            payload["suggested"] = suggested
        return JsonResponse(payload)


class UzhvPrivatizationHistoryView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Короткая история заявлений по гражданину или помещению."""

    required_action = "view"

    def get(self, request):
        kind = (request.GET.get("kind") or "").strip()
        raw_id = request.GET.get("id") or ""
        if not raw_id.isdigit():
            return JsonResponse({"ok": False, "items": []})
        pk = int(raw_id)
        subsystem = self.get_subsystem()
        qs = HousingContract.objects.filter(subsystem=subsystem)
        if kind == "citizen":
            from delayu.models_uzhv import HousingCitizen

            citizen = HousingCitizen.objects.filter(pk=pk, subsystem=subsystem).first()
            if citizen is None:
                return JsonResponse({"ok": False, "items": []})
            qs = qs.filter(
                Q(citizen=citizen)
                | Q(
                    premise__privatization_family__last_name__iexact=citizen.last_name,
                    premise__privatization_family__first_name__iexact=citizen.first_name,
                )
            ).distinct()
        elif kind == "premise":
            qs = qs.filter(premise_id=pk)
        else:
            return JsonResponse({"ok": False, "items": []})
        return JsonResponse(
            {"ok": True, "items": _history_items(qs.order_by("-received_on", "-pk"))}
        )


def _appeal_history_items(qs):
    items = []
    for appeal in qs[:8]:
        when = appeal.received_at
        items.append(
            {
                "number": appeal.appeal_number,
                "date": when.strftime("%d.%m.%Y") if when else "",
                "status": appeal.get_status_display(),
                "title": (appeal.subject or "")[:120],
                "url": reverse("uzhv-appeal-edit", args=[appeal.pk]),
            }
        )
    return items


class UzhvContractHistoryView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """История договоров и обращений по гражданину или помещению."""

    required_action = "view"

    def get(self, request):
        from delayu.models_uzhv import HousingAppeal, HousingCitizen, MunicipalPremise

        kind = (request.GET.get("kind") or "").strip()
        raw_id = request.GET.get("id") or ""
        if not raw_id.isdigit():
            return JsonResponse({"ok": False, "contracts": [], "appeals": []})
        pk = int(raw_id)
        subsystem = self.get_subsystem()
        contracts = HousingContract.objects.filter(subsystem=subsystem)
        appeals = HousingAppeal.objects.filter(subsystem=subsystem)
        if kind == "citizen":
            citizen = HousingCitizen.objects.filter(pk=pk, subsystem=subsystem).first()
            if citizen is None:
                return JsonResponse({"ok": False, "contracts": [], "appeals": []})
            contracts = contracts.filter(citizen=citizen)
            appeals = appeals.filter(citizen=citizen)
        elif kind == "premise":
            premise = (
                MunicipalPremise.objects.filter(pk=pk, building__subsystem=subsystem)
                .select_related("building")
                .first()
            )
            if premise is None:
                return JsonResponse({"ok": False, "contracts": [], "appeals": []})
            contracts = contracts.filter(premise=premise)
            appeals = appeals.filter(Q(premise=premise) | Q(building=premise.building, premise__isnull=True))
        else:
            return JsonResponse({"ok": False, "contracts": [], "appeals": []})
        exclude = request.GET.get("exclude") or ""
        if exclude.isdigit():
            contracts = contracts.exclude(pk=int(exclude))
        return JsonResponse(
            {
                "ok": True,
                "contracts": _history_items(contracts.order_by("-signed_at", "-pk")),
                "appeals": _appeal_history_items(appeals.order_by("-received_at", "-pk")),
            }
        )


class UzhvContractTypeSeqView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Следующий порядковый номер выбранного вида договора."""

    required_action = "view"

    def get(self, request):
        from delayu.services.uzhv import next_type_seq

        kind = (request.GET.get("type") or "").strip()
        known = {choice[0] for choice in HousingContract.ContractType.choices}
        if kind not in known:
            return JsonResponse({"ok": False, "seq": None})
        return JsonResponse({"ok": True, "seq": next_type_seq(self.get_subsystem(), kind)})


class UzhvPrivatizationReceptionView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Значок сверки номера РК. Сохранение заявления этот запрос не делает."""

    required_action = "view"

    def get(self, request):
        from datetime import datetime

        raw_day = (request.GET.get("day") or "").strip()
        on = None
        if raw_day:
            try:
                on = datetime.strptime(raw_day[:10], "%Y-%m-%d").date()
            except ValueError:
                on = None
        number = request.GET.get("number") or ""
        result = preview_reception_number(number, on=on)
        request.session["uzhv_reception_check"] = remember_reception(number, on, result)
        return JsonResponse(result)


class UzhvPrivatizationAddressView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Подсказки улицы, дома и квартиры из жилфонда. Сохранение этот запрос не делает."""

    required_action = "view"

    def get(self, request):
        payload = address_choices(
            self.get_subsystem(),
            request.GET.get("part") or "street",
            request.GET.get("q") or "",
            request.GET.get("street") or "",
            request.GET.get("house") or "",
        )
        return JsonResponse(payload)


class UzhvPrivatizationPremiseView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Адрес, площади и семья выбранного помещения. Карточка подставляет их без перезагрузки."""

    required_action = "view"

    def get(self, request):
        from delayu.models_uzhv import MunicipalPremise

        premise = (
            MunicipalPremise.objects.filter(
                pk=request.GET.get("id") or 0,
                building__subsystem=self.get_subsystem(),
            )
            .select_related("building")
            .first()
        )
        if premise is None:
            return JsonResponse({"ok": False, "family": []})
        return JsonResponse(premise_snapshot(premise))


class UzhvPrivatizationPremiseAddView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Квартира в уже существующем доме. Новый дом не создаётся."""

    required_action = "view"

    def post(self, request):
        from django.core.exceptions import PermissionDenied

        from delayu.services.access import user_can
        from delayu.services.uzhv_fund_hub import receive_apartment

        if not (
            user_can(request.user, "U01", "create") or user_can(request.user, "U01", "change")
        ):
            raise PermissionDenied
        result = receive_apartment(
            self.get_subsystem(),
            request.POST.get("building"),
            request.POST.get("number"),
            request.POST.get("area"),
            request.POST.get("rooms"),
        )
        return JsonResponse(result, status=200 if result.get("ok") else 400)


def _keep_address(address, posted):
    if not address or not posted:
        return
    for key, field in (
        ("street", "case_street"),
        ("house", "case_house"),
        ("okrug", "case_okrug"),
        ("flat", "case_flat"),
    ):
        if field in posted:
            address[key] = posted.get(field) or ""


def _keep_posted(values, posted):
    if not posted:
        return
    for key in (
        "universal_number",
        "delo_number",
        "received_on",
        "registered_time",
        "execution_on",
        "contract_on",
        "result_on",
        "issued_on",
        "assigned_on",
        "mfc_number",
        "contract_requisites",
        "result_comment",
        "archive_place",
        "case_living_area",
        "case_total_area",
        "case_cadastral",
        "application_status",
        "refusal_reason",
    ):
        if key in posted:
            values[key] = posted.get(key) or ""
    values["notary"] = posted.get("notary") == "1"
    values["in_deprivatization"] = posted.get("in_deprivatization") == "1"


def _card_context(request, contract, subsystem, creating=False):
    from delayu.services.uzhv_contract_desk import refusal_choices

    from delayu.services.uzhv_contract_desk import ensure_contract_desk_storage

    ensure_contract_desk_storage()
    living, total, cadastral = (None, None, "")
    if contract is not None and (contract.pk or contract.premise_id or contract.case_cadastral):
        living, total, cadastral = area_initial(contract)
    elif contract is not None and contract.pk:
        living, total, cadastral = area_initial(contract)
    if contract is not None and not contract.pk and not contract.premise_id:
        living, total, cadastral = None, None, ""
    reasons = refusal_choices(subsystem) if contract is not None else []
    current = (contract.refusal_reason or "") if contract is not None and contract.pk else ""
    selected = [part.strip() for part in current.replace(" | ", "\n").split("\n") if part.strip()]
    known = {name for name, _label in reasons}
    for part in selected:
        if part not in known:
            reasons = [(part, part), *reasons]
    clock = ""
    if contract is not None and contract.registered_time:
        clock = contract.registered_time.strftime("%H:%M")
    def day(value):
        return value.isoformat() if value else ""
    def area(value):
        return "" if value is None else f"{value:.2f}"
    values = {
        "universal_number": universal_from(contract) if contract is not None else "",
        "delo_number": (contract.delo_number or "") if contract is not None else "",
        "delo_checked": bool(contract.delo_checked) if contract is not None and contract.pk else False,
        "received_on": day(contract.received_on or contract.signed_at) if contract is not None else "",
        "registered_time": clock,
        "execution_on": day(contract.execution_on) if contract is not None else "",
        "contract_on": day(contract.contract_on) if contract is not None else "",
        "result_on": day(contract.result_on) if contract is not None else "",
        "issued_on": day(contract.issued_on) if contract is not None else "",
        "assigned_on": day(contract.assigned_on) if contract is not None else "",
        "mfc_number": (contract.mfc_number or "") if contract is not None else "",
        "contract_requisites": (contract.contract_requisites or "") if contract is not None else "",
        "result_comment": (contract.result_comment or "") if contract is not None else "",
        "archive_place": (contract.archive_place or "") if contract is not None else "",
        "case_living_area": area(living),
        "case_total_area": area(total),
        "case_cadastral": cadastral or "",
        "notary": bool(contract.notary) if contract is not None else False,
        "in_deprivatization": bool(contract.in_deprivatization) if contract is not None else False,
        "application_status": (contract.application_status or "") if contract is not None else "",
        "refusal_reason": current,
    }
    lines = package_lines(contract if contract is not None and contract.pk else None)
    executor = ""
    if contract is not None and getattr(contract, "executor_id", None):
        person = contract.executor
        executor = " ".join(
            part for part in (person.last_name, person.first_name) if part
        ).strip() or person.username
    elif contract is not None and contract.pk:
        from delayu.services.uzhv_contract_process import staff_caption

        executor = staff_caption(contract.notes)
    execution = contract.execution_on if contract is not None and contract.pk else None
    return {
        "contract": None if creating or contract is None or not contract.pk else contract,
        "address": address_for(contract),
        "family": family_rows(contract) if contract is not None and contract.pk else [],
        "new_people": new_people(request.POST) if request.method == "POST" else [],
        "package": lines,
        "package_groups": package_groups(lines),
        "brief": clerk_brief(
            lines,
            number=values["universal_number"],
            execution=execution,
            executor=executor,
        ),
        "values": values,
        "statuses": HousingContract.ApplicationStatus.choices,
        "reasons": reasons,
        "refusal_selected": selected,
        "saumi_note": _saumi_note(contract),
        "attachments": contract.attachments.all() if contract is not None and contract.pk else [],
        "can_change": _can(request.user, "change"),
        "can_delete": bool(
            contract is not None
            and contract.pk
            and "ugv:" not in (contract.notes or "")
            and _can(request.user, "delete")
        ),
        "saved": request.GET.get("saved") == "1",
        "imported": bool(contract is not None and contract.pk and "ugv:" in (contract.notes or "")),
        "building_cadastral": (
            contract.premise.building.cadastral_number
            if contract is not None and contract.premise_id and contract.premise.building.cadastral_number
            else ""
        ),
    }


class UzhvContractLinksView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/contract_links.html"
    page_title = "Связи договоров"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        query = (self.request.GET.get("q") or "").strip()
        gaps = link_gaps(subsystem, query=query)
        linked = HousingContract.objects.filter(
            subsystem=subsystem, predecessor__isnull=False
        ).count()
        ctx["query"] = query
        ctx["gaps"] = gaps
        ctx["gap_count"] = len(gaps)
        ctx["gap_limited"] = len(gaps) >= 50
        ctx["linked_count"] = linked
        ctx["linked_word"] = ru_noun(linked, "связь", "связи", "связей")
        ctx["gap_word"] = ru_noun(len(gaps), "помещение", "помещения", "помещений")
        ctx["can_change"] = _can(self.request.user, "change")
        return ctx

    def post(self, request):
        if not _can(request.user, "change"):
            messages.error(request, "Недостаточно прав, чтобы отмечать связь.")
            return redirect("uzhv-contract-links")
        if request.POST.get("action") == "link_clear":
            count = link_unambiguous(self.get_subsystem())
            messages.success(
                request,
                f"Отмечено однозначных связей: {count}. Где предыдущих договоров больше одного, выбор остаётся на карточке.",
            )
            return redirect("uzhv-contract-links")
        sub = self.get_subsystem()
        later = get_object_or_404(HousingContract, pk=request.POST.get("later") or 0, subsystem=sub)
        earlier = get_object_or_404(HousingContract, pk=request.POST.get("earlier") or 0, subsystem=sub)
        expected = SUCCESSOR_OF.get(later.contract_type)
        if expected != earlier.contract_type or not later.premise_id or later.premise_id != earlier.premise_id:
            messages.error(request, "Связь ставится по одному помещению: дети-сироты → социальный найм → приватизация.")
            return redirect("uzhv-contract-links")
        later.predecessor = earlier
        later.save(update_fields=["predecessor"])
        messages.success(request, f"{later.contract_number} продолжает {earlier.contract_number}.")
        query = (request.POST.get("q") or "").strip()
        target = reverse("uzhv-contract-links")
        if query:
            target = f"{target}?{urlencode({'q': query})}"
        return redirect(target)


__all__ = [
    'UzhvContractModalView',
    'UzhvContractsListView',
    'UzhvContractCreateView',
    'UzhvContractUpdateView',
    'UzhvContractConsentsView',
    'UzhvContractConsentDocumentView',
    'UzhvContractImportView',
    'UzhvPrivatizationListView',
    'UzhvContractLinksView',
]

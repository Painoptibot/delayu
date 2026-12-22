"""P17. Кабинет арендатора и рассмотрение заявок на доступ в департаменте."""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import ListView, TemplateView

from delayu.models_property_contracts import LeaseContract
from delayu.models_property_requests import PropertyAppeal, TenantAccess
from delayu.property.casework import CaseworkView, docx_response, xlsx_response
from delayu.services import property_settlement as st
from delayu.services import property_tenant as svc
from delayu.services.property_debt import contract_balance

T = TenantAccess


class TenantView(CaseworkView):
    module_code = "P17"

    @property
    def is_manager(self) -> bool:
        return self.can("delete")

    def subjects(self):
        if not hasattr(self, "_subjects"):
            self._subjects = svc.tenant_subjects(self.get_subsystem(), self.request.user, self.get_membership())
        return self._subjects

    def contract_or_404(self, pk) -> LeaseContract:
        qs = LeaseContract.objects.filter(subsystem=self.get_subsystem()).select_related("tenant", "lessor")
        if not self.is_manager:
            qs = qs.filter(tenant__in=self.subjects(), status__in=svc.VISIBLE)
        return get_object_or_404(qs, pk=pk)


class TenantHomeView(TenantView, TemplateView):
    template_name = "property/tenant_home.html"
    page_title = "Кабинет арендатора"

    def get(self, request, *args, **kwargs):
        if self.is_manager and not self.subjects().exists():
            return redirect("property-tenant-access")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        self.require("create")
        subsystem, user = self.get_subsystem(), request.user
        try:
            if action == "access":
                svc.request_access(subsystem, user, inn=request.POST.get("inn", ""),
                                   contract_number=request.POST.get("contract_number", ""),
                                   via_esia=bool(request.session.get("sso_provider_id")))
                messages.success(request, "Заявка на доступ направлена в департамент.")
            elif action == "ask":
                subject = get_object_or_404(self.subjects(), pk=request.POST.get("subject") or 0)
                contract = None
                if request.POST.get("contract"):
                    contract = self.contract_or_404(request.POST["contract"])
                appeal = svc.ask(subsystem, user, subject=subject, contract=contract,
                                 summary=request.POST.get("summary", "").strip(),
                                 kind=request.POST.get("kind") or PropertyAppeal.Kind.TENANT)
                messages.success(request, f"Обращение зарегистрировано: № {appeal.number}, ответ до {appeal.deadline:%d.%m.%Y}.")
        except svc.TenantError as exc:
            messages.error(request, str(exc))
        return redirect("property-tenant")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        subjects = list(self.subjects())
        rows = svc.overview(subsystem, subjects)
        ctx.update(
            subjects=subjects, rows=rows,
            total_debt=sum((r["balance"]["debt"] for r in rows), Decimal(0)),
            total_penalty=sum((r["balance"]["penalty_debt"] for r in rows), Decimal(0)),
            appeals=svc.appeals_qs(subsystem, subjects)[:20],
            pending=T.objects.filter(user=self.request.user, status=T.Status.PENDING).select_related("subject"),
            refused=T.objects.filter(user=self.request.user, status=T.Status.REJECTED).select_related("subject")[:3],
            ask_kinds=[(k, label) for k, label in PropertyAppeal.Kind.choices
                       if k in (PropertyAppeal.Kind.TENANT, PropertyAppeal.Kind.EXTRACT, PropertyAppeal.Kind.BUYOUT)],
            can_create=self.can("create"),
        )
        return ctx


def _period(request) -> tuple[date, date]:
    today = timezone.localdate()
    start = parse_date(request.GET.get("start") or "") or date(today.year, 1, 1)
    end = parse_date(request.GET.get("end") or "") or today
    if end < start:
        start, end = end, start
    return start, end


class TenantContractView(TenantView, TemplateView):
    template_name = "property/tenant_contract.html"

    def get(self, request, *args, **kwargs):
        contract = self.contract_or_404(kwargs["pk"])
        start, end = _period(request)
        export = request.GET.get("export")
        if export == "statement":
            return xlsx_response(st.statement_xlsx(st.statement(contract, start, end)), f"raschety_{contract.pk}.xlsx")
        if export == "reconciliation":
            return docx_response(st.reconciliation_docx(contract, start, end), f"akt_sverki_{contract.pk}.docx")
        if export == "receipt":
            balance = contract_balance(contract, timezone.localdate())
            try:
                amount = Decimal(request.GET.get("amount") or 0)
            except InvalidOperation as exc:
                raise Http404 from exc
            if amount <= 0:
                amount = balance["debt"] + balance["penalty_debt"]
            if amount <= 0:
                messages.info(request, "Задолженности нет — укажите сумму платежа.")
                return redirect("property-tenant-contract", pk=contract.pk)
            purpose = f"Оплата по договору {contract.number} от {contract.signed_at:%d.%m.%Y}"
            response = HttpResponse(st.receipt_pdf(contract, amount, purpose), content_type="application/pdf")
            response["Content-Disposition"] = f'attachment; filename="kvitanciya_{contract.pk}.pdf"'
            return response
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self.contract_or_404(kwargs["pk"])
        start, end = _period(self.request)
        ctx.update(contract=contract, page_title=f"Договор {contract.number}", start=start, end=end,
                   data=st.statement(contract, start, end), balance=contract_balance(contract, timezone.localdate()),
                   items=contract.items.select_related("object"))
        return ctx


class TenantAccessListView(TenantView, ListView):
    template_name = "property/tenant_access.html"
    context_object_name = "accesses"
    paginate_by = 50
    page_title = "Доступ арендаторов к кабинету"

    def get_queryset(self):
        self.require("delete")
        qs = T.objects.filter(subsystem=self.get_subsystem()).select_related("user", "subject", "decided_by")
        status = self.request.GET.get("status", T.Status.PENDING)
        if status in T.Status.values:
            qs = qs.filter(status=status)
        return qs

    def post(self, request, *args, **kwargs):
        self.require("delete")
        access = get_object_or_404(T, subsystem=self.get_subsystem(), pk=request.POST.get("access") or 0)
        action, note = request.POST.get("action"), request.POST.get("note", "").strip()
        try:
            if action == "approve":
                svc.approve(access, user=request.user)
            elif action == "reject":
                svc.reject(access, user=request.user, note=note)
            elif action == "revoke":
                svc.revoke(access, user=request.user, note=note)
            messages.success(request, "Сохранено.")
        except svc.TenantError as exc:
            messages.error(request, str(exc))
        return redirect(f"{request.path}?status={request.POST.get('back', T.Status.PENDING)}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(statuses=T.Status.choices, current=self.request.GET.get("status", T.Status.PENDING))
        return ctx

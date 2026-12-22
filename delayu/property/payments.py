"""Платежи и расчёты: поступления, загрузка выписок, разноска, уточнения, возвраты, ОСВ, закрытие периода."""

from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import DetailView, FormView, ListView, TemplateView

from delayu.models_property_contracts import LeaseContract
from delayu.models_property_payments import (
    Payment,
    PaymentAllocation,
    PaymentImport,
    PaymentRefund,
    PeriodClosing,
    PropertySettings,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_ai as ai
from delayu.services import property_payments as pay
from delayu.services import property_settlement as st

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _file(content: bytes, content_type: str, name: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


def _parse_date(value, default: date) -> date:
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return default


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _contract_choices(subsystem):
    return (LeaseContract.objects.filter(subsystem=subsystem, status__in=pay.LIVE_CONTRACT)
            .select_related("tenant").order_by("number"))


class ContractChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.number} — {obj.tenant.name} (ИНН {obj.tenant.inn or '—'})"


class PaymentsView(PropertyView):
    module_code = "P05"

    def payments_qs(self):
        return Payment.objects.filter(subsystem=self.get_subsystem())


# --- реестр поступлений ------------------------------------------------------------------

class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["date", "amount", "doc_number", "doc_date", "payer_name", "payer_inn", "payer_kpp", "kbk", "oktmo",
                  "uin", "purpose"]
        widgets = {"date": DATE_WIDGET, "doc_date": DATE_WIDGET, "purpose": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["amount"].min_value = Decimal("0.01")
        style_fields(self)


class PaymentListView(PaymentsView, ListView):
    template_name = "property/payment_list.html"
    context_object_name = "payments"
    paginate_by = 50

    def get_queryset(self):
        qs = self.payments_qs().select_related("contract", "source")
        params = self.request.GET
        if params.get("status") == "queue":
            qs = qs.filter(status__in=[Payment.Status.UNALLOCATED, Payment.Status.PARTIAL])
        elif params.get("status") in Payment.Status.values:
            qs = qs.filter(status=params["status"])
        start, end = params.get("start"), params.get("end")
        if start:
            qs = qs.filter(date__gte=_parse_date(start, date.min))
        if end:
            qs = qs.filter(date__lte=_parse_date(end, date.max))
        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(payer_name__icontains=q) | Q(payer_inn__startswith=q) | Q(doc_number=q) | Q(uin=q)
                           | Q(purpose__icontains=q) | Q(contract__number__icontains=q))
        return qs.order_by("-date", "-pk")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        stats = dict(self.payments_qs().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        query = self.request.GET.copy()
        query.pop("page", None)
        queue = pay.unallocated(self.get_subsystem())
        ctx.update(
            page_title="Поступления",
            status_cards=[(code, label, stats.get(code, 0)) for code, label in Payment.Status.choices],
            queue_count=queue.count(), queue_amount=queue.aggregate(s=Sum("amount"))["s"] or Decimal(0),
            statuses=Payment.Status.choices, filters=self.request.GET, query_string=query.urlencode(),
            can_change=self.can("change"), closed_to=pay.closed_to(self.get_subsystem()),
        )
        return ctx


class PaymentCreateView(PaymentsView, FormView):
    template_name = "property/payment_form.html"
    form_class = PaymentForm
    required_action = "create"

    def get_initial(self):
        return {"date": timezone.localdate()}

    def form_valid(self, form):
        data = {f: form.cleaned_data[f] for f in PaymentForm.Meta.fields}
        payment, created = pay.create_payment(self.get_subsystem(), data, user=self.request.user)
        if not created:
            messages.warning(self.request, "Такой платёж уже загружен — открыта его карточка.")
            return redirect("property-payment-detail", pk=payment.pk)
        allocations = pay.auto_allocate(payment, user=self.request.user)
        if allocations:
            messages.success(self.request, f"Платёж внесён и разнесён автоматически: {payment.match_rule}.")
        else:
            messages.info(self.request, f"Платёж внесён и поставлен в очередь ручной разноски: {payment.match_rule}.")
        return redirect("property-payment-detail", pk=payment.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Новое поступление"
        return ctx


# --- карточка платежа ----------------------------------------------------------------------

class AllocateForm(forms.Form):
    contract = ContractChoiceField(label="Договор", queryset=LeaseContract.objects.none())
    amount = forms.DecimalField(label="Сумма, руб.", required=False, max_digits=18, decimal_places=2,
                                min_value=Decimal("0.01"), help_text="Пусто — весь свободный остаток")

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contract"].queryset = _contract_choices(subsystem)
        style_fields(self)


class ReasonForm(forms.Form):
    reason = forms.CharField(label="Причина", max_length=512)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class ClarifyForm(forms.Form):
    contract = ContractChoiceField(label="Договор", queryset=LeaseContract.objects.none(), required=False,
                                   help_text="Пусто — платёж вернётся в очередь разноски")
    kbk = forms.CharField(label="КБК", max_length=20, required=False)
    oktmo = forms.CharField(label="ОКТМО", max_length=11, required=False)
    uin = forms.CharField(label="УИН", max_length=25, required=False)
    reason = forms.CharField(label="Основание (письмо плательщика, уведомление казначейства)", max_length=512)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contract"].queryset = _contract_choices(subsystem)
        style_fields(self)


class RefundForm(forms.Form):
    amount = forms.DecimalField(label="Сумма к возврату, руб.", max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    reason = forms.CharField(label="Основание", max_length=512)
    recipient = forms.CharField(label="Реквизиты получателя", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class PaymentDetailView(PaymentsView, DetailView):
    template_name = "property/payment_detail.html"
    context_object_name = "payment"

    def get_queryset(self):
        return self.payments_qs().select_related("contract", "contract__tenant", "source", "author")

    def post(self, request, *args, **kwargs):
        payment = self.get_object()
        subsystem = self.get_subsystem()
        action = request.POST.get("action")
        needs = "delete" if action == "refund_status" else "change"
        if not self.can(needs):
            raise PermissionDenied
        try:
            if action == "allocate":
                form = AllocateForm(request.POST, subsystem=subsystem)
                if not form.is_valid():
                    raise pay.PaymentError("Выберите договор и проверьте сумму")
                created = pay.allocate(payment, form.cleaned_data["contract"], amount=form.cleaned_data["amount"],
                                       user=request.user, rule="вручную")
                messages.success(request, f"Разнесено: {sum((a.amount for a in created), Decimal(0))} руб.")
            elif action == "cancel":
                allocation = get_object_or_404(payment.allocations, pk=request.POST.get("allocation"))
                form = ReasonForm(request.POST)
                if not form.is_valid():
                    raise pay.PaymentError("Укажите причину отмены")
                pay.cancel_allocation(allocation, user=request.user, reason=form.cleaned_data["reason"])
                messages.success(request, "Разноска отменена.")
            elif action == "cancel_all":
                form = ReasonForm(request.POST)
                if not form.is_valid():
                    raise pay.PaymentError("Укажите причину отмены")
                count = pay.cancel_all(payment, user=request.user, reason=form.cleaned_data["reason"])
                messages.success(request, f"Отменено разносок: {count}.")
            elif action == "auto":
                created = pay.auto_allocate(payment, user=request.user)
                payment.refresh_from_db()
                if created:
                    messages.success(request, f"Разнесено автоматически: {payment.match_rule}.")
                else:
                    messages.warning(request, f"Автоматически не сопоставлен: {payment.match_rule}.")
            elif action == "clarify":
                form = ClarifyForm(request.POST, subsystem=subsystem)
                if not form.is_valid():
                    raise pay.PaymentError("Укажите основание уточнения")
                d = form.cleaned_data
                clar = pay.clarify(payment, reason=d["reason"], contract=d["contract"], kbk=d["kbk"], oktmo=d["oktmo"],
                                   uin=d["uin"], user=request.user)
                messages.success(request, f"Уведомление об уточнении № {clar.number} оформлено.")
            elif action == "refund":
                form = RefundForm(request.POST)
                if not form.is_valid():
                    raise pay.PaymentError("Укажите сумму и основание возврата")
                refund = pay.create_refund(payment, user=request.user, **form.cleaned_data)
                messages.success(request, f"Заявка на возврат № {refund.number} создана.")
            elif action == "refund_status":
                refund = get_object_or_404(payment.refunds, pk=request.POST.get("refund"))
                pay.set_refund_status(refund, request.POST.get("status", ""),
                                      _parse_date(request.POST.get("day"), timezone.localdate()))
                messages.success(request, f"Заявка № {refund.number}: {refund.get_status_display().lower()}.")
            elif action == "ai_pick":
                pick = ai.payment_ai_pick(payment, ai.payment_candidates(payment), request.user)
                request.session[f"payment-ai-pick:{payment.pk}"] = {
                    "contract": pick["choice"]["contract"].pk if pick["choice"] else None, "reason": pick["reason"],
                    "model": pick.get("model") or "", "offline": pick.get("offline", ""),
                }
        except pay.PaymentError as exc:
            messages.error(request, str(exc))
        return redirect("property-payment-detail", pk=payment.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        payment = self.object
        subsystem = self.get_subsystem()
        free = pay.free_amount(payment)
        suggested, rule = (None, "")
        if free > 0:
            suggested, rule = pay.match_contract(payment)
        refunds = payment.refunds.select_related("author")
        candidates = ai.payment_candidates(payment) if free > 0 else []
        ai_pick = self.request.session.get(f"payment-ai-pick:{payment.pk}") if free > 0 else None
        if ai_pick and not suggested and ai_pick["contract"]:
            suggested = next((c["contract"] for c in candidates if c["contract"].pk == ai_pick["contract"]), None)
        ctx.update(
            candidates=candidates, ai_pick=ai_pick, ai_status=ai.status(subsystem) if candidates else None,
            page_title=str(payment),
            allocations=payment.allocations.select_related("contract", "author", "cancelled_by").order_by("created_at"),
            clarifications=payment.clarifications.select_related("author"),
            refunds=[(r, sorted(pay.REFUND_FLOW.get(r.status, set()))) for r in refunds],
            refund_labels=dict(PaymentRefund.Status.choices),
            allocated=pay.allocated_total(payment), refunded=pay.refunded_total(payment), free=free,
            suggested=suggested, suggested_rule=rule,
            allocate_form=AllocateForm(subsystem=subsystem, initial={"contract": suggested.pk if suggested else None}),
            reason_form=ReasonForm(),
            clarify_form=ClarifyForm(subsystem=subsystem, initial={"kbk": payment.kbk, "oktmo": payment.oktmo,
                                                                    "uin": payment.uin}),
            refund_form=RefundForm(initial={"amount": free if free > 0 else None, "recipient": payment.payer_name}),
            can_change=self.can("change"), can_approve=self.can("delete"),
            closed_to=pay.closed_to(subsystem),
        )
        return ctx


# --- загрузка выписок ------------------------------------------------------------------------

class StatementUploadForm(forms.Form):
    file = forms.FileField(label="Файл выписки", help_text="Клиент-банк (1CClientBankExchange, .txt) или таблица XLSX / CSV")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class StatementImportView(PaymentsView, FormView):
    template_name = "property/payment_imports.html"
    form_class = StatementUploadForm

    def post(self, request, *args, **kwargs):
        if not self.can("create"):
            raise PermissionDenied
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        upload = form.cleaned_data["file"]
        try:
            batch = pay.import_statement(self.get_subsystem(), upload.read(), upload.name, user=self.request.user)
        except pay.PaymentError as exc:
            messages.error(self.request, str(exc))
            return redirect("property-payment-imports")
        messages.success(self.request, f"Загружено платежей: {batch.created} из {batch.total}, повторов {batch.duplicates}, "
                                       f"разнесено автоматически {batch.allocated}.")
        return redirect("property-payment-import-detail", pk=batch.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Загрузка выписок",
            imports=PaymentImport.objects.filter(subsystem=self.get_subsystem()).select_related("author")[:100],
            columns=[(code, aliases[0]) for code, aliases in pay.TABLE_COLUMNS.items()],
            can_create=self.can("create"),
        )
        return ctx


class StatementImportDetailView(PaymentsView, DetailView):
    template_name = "property/payment_import_detail.html"
    context_object_name = "batch"

    def get_queryset(self):
        return PaymentImport.objects.filter(subsystem=self.get_subsystem())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title=str(self.object), payments=self.object.payments.select_related("contract").order_by("pk"))
        return ctx


# --- возвраты ------------------------------------------------------------------------------

class RefundListView(PaymentsView, ListView):
    template_name = "property/payment_refunds.html"
    context_object_name = "refunds"
    paginate_by = 50

    def get_queryset(self):
        qs = PaymentRefund.objects.filter(payment__subsystem=self.get_subsystem()).select_related("payment", "author")
        if self.request.GET.get("status") in PaymentRefund.Status.values:
            qs = qs.filter(status=self.request.GET["status"])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        status = self.request.GET.get("status")
        ctx.update(page_title="Возвраты", statuses=PaymentRefund.Status.choices, filters=self.request.GET,
                   query_string=f"status={status}" if status in PaymentRefund.Status.values else "")
        return ctx


# --- ОСВ, задолженность, закрытие периода --------------------------------------------------

def _groups():
    return [(code, label) for code, (label, _) in st.GROUPS.items()]


class OsvView(PaymentsView, TemplateView):
    template_name = "property/osv.html"

    def get_params(self):
        today = timezone.localdate()
        params = self.request.GET
        start = _parse_date(params.get("start"), date(today.year, 1, 1))
        end = _parse_date(params.get("end"), today)
        group = params.get("group") if params.get("group") in st.GROUPS else ""
        return start, end, group, (params.get("kbk") or "").strip()

    def get(self, request, *args, **kwargs):
        start, end, group, kbk = self.get_params()
        self.data = st.osv(self.get_subsystem(), start, end, group=group, kbk=kbk)
        if request.GET.get("export") == "xlsx":
            return _file(st.osv_xlsx(self.data), XLSX, f"osv_{start:%Y%m%d}_{end:%Y%m%d}.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        start, end, group, kbk = self.get_params()
        query = self.request.GET.copy()
        query["export"] = "xlsx"
        ctx.update(page_title="Оборотно-сальдовая ведомость", data=self.data, start=start, end=end, group=group, kbk=kbk,
                   groups=_groups(), export_query=query.urlencode(), closed_to=pay.closed_to(self.get_subsystem()))
        return ctx


class DebtReportView(PaymentsView, TemplateView):
    template_name = "property/debt_report.html"

    def get_params(self):
        on_date = _parse_date(self.request.GET.get("on_date"), timezone.localdate())
        group = self.request.GET.get("group") if self.request.GET.get("group") in st.GROUPS else ""
        return on_date, group

    def get(self, request, *args, **kwargs):
        on_date, group = self.get_params()
        self.data = st.debt_report(self.get_subsystem(), on_date, group=group)
        if request.GET.get("export") == "xlsx":
            return _file(st.debt_xlsx(self.data), XLSX, f"zadolzhennost_{on_date:%Y%m%d}.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        on_date, group = self.get_params()
        query = self.request.GET.copy()
        query["export"] = "xlsx"
        ctx.update(page_title="Задолженность", data=self.data, on_date=on_date, group=group, groups=_groups(),
                   export_query=query.urlencode())
        return ctx


class ClosingForm(forms.Form):
    day = forms.DateField(label="Закрыть период по", widget=DATE_WIDGET)
    note = forms.CharField(label="Комментарий", max_length=512, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class ClosingView(PaymentsView, TemplateView):
    template_name = "property/closings.html"

    def post(self, request, *args, **kwargs):
        if not self.can("delete"):
            raise PermissionDenied
        subsystem = self.get_subsystem()
        action = request.POST.get("action")
        try:
            if action == "close":
                form = ClosingForm(request.POST)
                if not form.is_valid():
                    raise pay.PaymentError("Укажите дату закрытия")
                closing = st.close_period(subsystem, form.cleaned_data["day"], user=request.user,
                                          note=form.cleaned_data["note"])
                messages.success(request, f"Период закрыт по {closing.closed_to:%d.%m.%Y}. Сальдо зафиксировано по "
                                          f"{closing.balances.count()} договорам.")
            elif action == "reopen":
                day = st.reopen_last(subsystem)
                messages.warning(request, f"Закрытие по {day:%d.%m.%Y} отменено.")
            elif action == "verify":
                closing = get_object_or_404(PeriodClosing, subsystem=subsystem, pk=request.POST.get("closing"))
                diffs = st.verify_closing(closing)
                if diffs:
                    messages.error(request, "Расхождения с зафиксированным сальдо: " + "; ".join(diffs[:20]))
                else:
                    messages.success(request, f"Сальдо на {closing.closed_to:%d.%m.%Y} совпадает с текущим расчётом.")
        except pay.PaymentError as exc:
            messages.error(request, str(exc))
        return redirect("property-closings")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        last = pay.closed_to(subsystem)
        today = timezone.localdate()
        default = _month_start(today) - timedelta(days=1)
        closings = (PeriodClosing.objects.filter(subsystem=subsystem).select_related("author")
                    .annotate(contracts=Count("balances"), debt=Sum("balances__debt"), penalty=Sum("balances__penalty_debt")))
        ctx.update(page_title="Закрытие периода", closings=closings, closed_to=last,
                   form=ClosingForm(initial={"day": default}), can_close=self.can("delete"))
        return ctx


# --- настройки ------------------------------------------------------------------------------

class SettingsForm(forms.ModelForm):
    class Meta:
        model = PropertySettings
        fields = ["payee_name", "payee_inn", "payee_kpp", "treasury_account", "corr_account", "bik", "bank_name",
                  "default_oktmo", "allocation_order"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class SettingsView(PaymentsView, FormView):
    template_name = "property/payment_settings.html"
    form_class = SettingsForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = pay.settings_for(self.get_subsystem())
        return kwargs

    def post(self, request, *args, **kwargs):
        if not self.can("delete"):
            raise PermissionDenied
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        form.save()
        messages.success(self.request, "Настройки расчётов сохранены.")
        return redirect("property-payment-settings")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Настройки расчётов", can_edit=self.can("delete"))
        return ctx


# --- документы по договору ------------------------------------------------------------------

class ContractDocumentView(PropertyView, TemplateView):
    """Свод расчётов (XLSX), акт сверки (DOCX), квитанция с QR-кодом (PDF)."""

    module_code = "P03"

    def get(self, request, *args, **kwargs):
        contract = get_object_or_404(LeaseContract.objects.filter(subsystem=self.get_subsystem())
                                     .select_related("tenant", "lessor"), pk=kwargs["pk"])
        today = timezone.localdate()
        start = _parse_date(request.GET.get("start"), contract.date_from)
        end = _parse_date(request.GET.get("end"), today)
        safe = "".join(ch if ch.isalnum() else "_" for ch in contract.number)
        kind = kwargs["kind"]
        if kind == "statement":
            return _file(st.statement_xlsx(st.statement(contract, start, end)), XLSX, f"svod_{safe}.xlsx")
        if kind == "reconciliation":
            return _file(st.reconciliation_docx(contract, start, end), DOCX, f"akt_sverki_{safe}.docx")
        if kind == "receipt":
            try:
                amount = Decimal(request.GET.get("amount") or "0").quantize(Decimal("0.01"))
            except ArithmeticError:
                amount = Decimal(0)
            if amount <= 0:
                messages.error(request, "Укажите сумму квитанции.")
                return redirect(reverse("property-contract-detail", args=[contract.pk]) + "?tab=payments")
            purpose = (request.GET.get("purpose") or "").strip() or f"Оплата по договору {contract.number} от {contract.signed_at:%d.%m.%Y}"
            pdf = st.receipt_pdf(contract, amount, purpose, uin=(request.GET.get("uin") or "").strip())
            return _file(pdf, "application/pdf", f"kvitanciya_{safe}.pdf")
        raise PermissionDenied


def contract_payments_context(contract) -> dict:
    """Вкладка «Расчёты» карточки договора."""
    today = timezone.localdate()
    allocations = (PaymentAllocation.objects.filter(contract=contract).select_related("payment", "cancelled_by")
                   .order_by("-posted_on", "-pk"))
    unallocated_same_inn = Payment.objects.none()
    if contract.tenant.inn:
        unallocated_same_inn = pay.unallocated(contract.subsystem).filter(payer_inn=contract.tenant.inn)
    return {
        "allocations": allocations, "payer_queue": unallocated_same_inn,
        "doc_start": contract.date_from, "doc_end": today,
        "receipt_purpose": f"Оплата по договору {contract.number} от {contract.signed_at:%d.%m.%Y}",
    }

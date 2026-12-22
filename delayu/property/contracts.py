"""Договоры аренды и иные договоры: реестр, заключение, карточка, ДС, прекращение, начисления, рассрочка."""

from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import (
    CalcMethod,
    FinancialObligation,
    LeaseContract,
    LeaseContractLink,
    PenaltyRule,
    PropertyAccrual,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.payments import contract_payments_context
from delayu.property.registry import PropertyView
from delayu.services import property_contracts as svc
from delayu.services import property_formula, property_installment
from delayu.services.access import user_can
from delayu.services.property_accrual import (
    AccrualError,
    accrue,
    contract_totals,
    reference_values,
    terms_on,
)
from delayu.services.property_debt import contract_balance
from delayu.services.property_penalty import PenaltyError, accrue_penalty, compute

C = LeaseContract
ERRORS = (svc.ContractError, AccrualError, PenaltyError, property_installment.InstallmentError, property_formula.FormulaError)


def _param_field(spec, initial=None):
    return forms.DecimalField(label=spec.get("label") or spec["code"], required=False, max_digits=20, decimal_places=6,
                              initial=initial, widget=forms.NumberInput(attrs={"class": "form-control", "step": "any"}))


class ContractForm(forms.ModelForm):
    class Meta:
        model = C
        fields = ["number", "signed_at", "kind", "basis", "lessor", "tenant", "date_from", "date_to", "purpose",
                  "egrn_number", "notes"]
        widgets = {"signed_at": DATE_WIDGET, "date_from": DATE_WIDGET, "date_to": DATE_WIDGET,
                   "notes": forms.Textarea(attrs={"rows": 2})}
        help_texts = {"number": "Пусто — номер присвоится автоматически", "date_to": "Пусто — бессрочный"}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.fields["number"].required = False
        subjects = PropertySubject.objects.filter(subsystem=subsystem, is_active=True)
        self.fields["lessor"].queryset = subjects
        self.fields["tenant"].queryset = subjects
        if not self.instance.pk:
            self.fields["lessor"].initial = subjects.filter(kind=PropertySubject.Kind.PUBLIC).values_list("pk", flat=True).first()
            self.fields["signed_at"].initial = timezone.localdate()
        style_fields(self)

    def clean_number(self):
        number = (self.cleaned_data.get("number") or "").strip()
        if number:
            dup = C.objects.filter(subsystem=self.subsystem, number=number).exclude(pk=self.instance.pk)
            if dup.exists():
                raise forms.ValidationError("Договор с таким номером уже есть.")
        return number

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            self.add_error("date_to", "Окончание раньше начала.")
        if data.get("lessor") and data.get("lessor") == data.get("tenant"):
            self.add_error("tenant", "Контрагент совпадает с арендодателем.")
        return data


class ObligationForm(forms.Form):
    object = forms.ModelChoiceField(label="Объект", queryset=PropertyObject.objects.none())
    area = forms.DecimalField(label="Площадь по договору, кв. м", required=False, max_digits=14, decimal_places=2)
    method = forms.ModelChoiceField(label="Методика расчёта", queryset=CalcMethod.objects.none(), required=False,
                                    help_text="Пусто — плата задаётся годовой суммой")
    periodicity = forms.ChoiceField(label="Периодичность", choices=FinancialObligation.Periodicity.choices)
    due_rule = forms.ChoiceField(label="Срок оплаты", choices=FinancialObligation.DueRule.choices)
    due_day = forms.IntegerField(label="Число месяца оплаты", min_value=1, max_value=31, initial=10)
    penalty_rule = forms.ModelChoiceField(label="Правило пени", queryset=PenaltyRule.objects.none(), required=False)
    kbk = forms.CharField(label="КБК", max_length=20, required=False)
    oktmo = forms.CharField(label="ОКТМО", max_length=11, required=False)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object"].queryset = PropertyObject.objects.filter(subsystem=subsystem).order_by("reg_number")
        self.methods = list(CalcMethod.objects.filter(subsystem=subsystem, is_active=True).order_by("name"))
        self.fields["method"].queryset = CalcMethod.objects.filter(pk__in=[m.pk for m in self.methods])
        self.fields["penalty_rule"].queryset = PenaltyRule.objects.filter(subsystem=subsystem)
        self.fields["penalty_rule"].initial = PenaltyRule.objects.filter(subsystem=subsystem).values_list("pk", flat=True).first()
        self.param_owners = {}
        for method in [None, *self.methods]:
            for spec in svc.param_specs(method):
                name = f"p_{spec['code']}"
                if name not in self.fields:
                    self.fields[name] = _param_field(spec)
                self.param_owners.setdefault(name, []).append(str(method.pk) if method else "")
        style_fields(self)

    def param_fields(self):
        return [(self[name], " ".join(owners)) for name, owners in self.param_owners.items()]

    def main_fields(self):
        return [f for f in self if not f.name.startswith("p_")]

    def params(self) -> dict:
        method = self.cleaned_data.get("method")
        return {spec["code"]: str(self.cleaned_data[f"p_{spec['code']}"])
                for spec in svc.param_specs(method) if self.cleaned_data.get(f"p_{spec['code']}") is not None}

    def clean(self):
        data = super().clean()
        method = data.get("method")
        missing = [s["label"] for s in svc.param_specs(method) if data.get(f"p_{s['code']}") is None]
        self.missing_params = missing
        return data


class ContractView(PropertyView):
    module_code = "P03"

    def contracts_qs(self):
        return C.objects.filter(subsystem=self.get_subsystem())


class ContractListView(ContractView, ListView):
    template_name = "property/contract_list.html"
    context_object_name = "contracts"
    paginate_by = 50
    page_title = "Договоры"

    def get_queryset(self):
        qs = self.contracts_qs().select_related("tenant").annotate(objects_count=Count("items"))
        params = self.request.GET
        if params.get("status") in C.Status.values:
            qs = qs.filter(status=params["status"])
        if params.get("kind") in C.Kind.values:
            qs = qs.filter(kind=params["kind"])
        if params.get("filter") == "ending":
            qs = qs.filter(pk__in=svc.ending_soon(self.get_subsystem()).values("pk"))
        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(tenant__name__icontains=q) | Q(tenant__inn__startswith=q)
                           | Q(items__object__cadastral_number__icontains=q) | Q(items__object__address__icontains=q)).distinct()
        return qs.order_by("-signed_at", "-pk")

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            response = HttpResponse(svc.contracts_xlsx(self.get_queryset()),
                                    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            response["Content-Disposition"] = 'attachment; filename="dogovory.xlsx"'
            return response
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        counts = dict(self.contracts_qs().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            status_cards=[(code, label, counts.get(code, 0)) for code, label in C.Status.choices],
            ending_count=svc.ending_soon(subsystem).count(),
            filters=self.request.GET, kinds=C.Kind.choices, statuses=C.Status.choices,
            query_string=query.urlencode(), can_create=self.can("create"),
        )
        return ctx


class ContractCreateView(ContractView, FormView):
    template_name = "property/contract_form.html"
    form_class = ContractForm
    required_action = "create"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        return kwargs

    def get_obligation_form(self):
        if not hasattr(self, "_ob_form"):
            data = self.request.POST if self.request.method == "POST" else None
            initial = {}
            obj_pk = self.request.GET.get("object")
            if obj_pk and obj_pk.isdigit():
                obj = PropertyObject.objects.filter(subsystem=self.get_subsystem(), pk=obj_pk).first()
                if obj:
                    initial = {"object": obj.pk, "area": obj.area}
            self._ob_form = ObligationForm(data, subsystem=self.get_subsystem(), initial=initial, prefix="ob")
        return self._ob_form

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        ob_form = self.get_obligation_form()
        if not (form.is_valid() and ob_form.is_valid()):
            return self.form_invalid(form)
        kind = form.cleaned_data["kind"]
        needs_params = kind not in (C.Kind.FREE_USE, C.Kind.SALE_INSTALLMENT)
        if needs_params and ob_form.missing_params:
            ob_form.add_error(None, "Укажите параметры расчёта: " + ", ".join(ob_form.missing_params))
            return self.form_invalid(form)
        d = ob_form.cleaned_data
        fields = {k: form.cleaned_data[k] for k in ContractForm.Meta.fields}
        try:
            contract = svc.create_contract(
                self.get_subsystem(), fields=fields, user=request.user,
                items=[{"object": d["object"], "area": d["area"]}],
                obligation={"method": d["method"], "periodicity": d["periodicity"], "due_rule": d["due_rule"],
                            "due_day": d["due_day"], "penalty_rule": d["penalty_rule"], "kbk": d["kbk"],
                            "oktmo": d["oktmo"]},
                params=ob_form.params() if needs_params else {},
            )
        except IntegrityError:
            form.add_error("number", "Договор с таким номером уже есть.")
            return self.form_invalid(form)
        messages.success(request, f"Договор {contract.number} создан как проект. Проверьте условия и активируйте.")
        return redirect("property-contract-detail", pk=contract.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(ob_form=self.get_obligation_form(), page_title="Новый договор", contract=None)
        return ctx


class ContractEditView(ContractView, FormView):
    template_name = "property/contract_form.html"
    form_class = ContractForm
    required_action = "change"

    def get_contract(self):
        return get_object_or_404(self.contracts_qs(), pk=self.kwargs["pk"])

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update(subsystem=self.get_subsystem(), instance=self.get_contract())
        return kwargs

    def form_valid(self, form):
        contract = form.save()
        messages.success(self.request, "Реквизиты договора сохранены. Изменение условий платы — через дополнительное соглашение.")
        return redirect("property-contract-detail", pk=contract.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self.get_contract()
        ctx.update(contract=contract, page_title=f"Договор {contract.number}")
        return ctx


# --- карточка ------------------------------------------------------------------------

class DayForm(forms.Form):
    day = forms.DateField(label="Дата", widget=DATE_WIDGET)

    def __init__(self, *args, label="Дата", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["day"].label = label
        self.fields["day"].initial = timezone.localdate()
        style_fields(self)


class AgreementForm(forms.Form):
    number = forms.CharField(label="Номер ДС", max_length=64)
    signed_at = forms.DateField(label="Дата подписания", widget=DATE_WIDGET)
    effective_from = forms.DateField(label="Вступает в силу с", widget=DATE_WIDGET)
    date_to = forms.DateField(label="Новый срок окончания договора", widget=DATE_WIDGET, required=False)
    description = forms.CharField(label="Что меняет", widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, obligation=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.specs = svc.param_specs(obligation.method) if obligation else []
        current = {}
        if obligation is not None:
            try:
                current = terms_on(obligation, timezone.localdate())
            except AccrualError:
                current = {}
        for spec in self.specs:
            self.fields[f"p_{spec['code']}"] = _param_field(spec, current.get(spec["code"]))
        style_fields(self)

    def params(self):
        return {s["code"]: str(self.cleaned_data[f"p_{s['code']}"]) for s in self.specs
                if self.cleaned_data.get(f"p_{s['code']}") is not None}


class TerminateForm(forms.Form):
    day = forms.DateField(label="Последний день действия", widget=DATE_WIDGET)
    reason = forms.CharField(label="Основание", max_length=512)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class LinkForm(forms.Form):
    to_contract = forms.ModelChoiceField(label="Связанный договор", queryset=C.objects.none())
    kind = forms.ChoiceField(label="Вид связи", choices=LeaseContractLink.Kind.choices)

    def __init__(self, *args, contract, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["to_contract"].queryset = C.objects.filter(subsystem=contract.subsystem).exclude(pk=contract.pk)
        style_fields(self)


class ScheduleForm(forms.Form):
    price = forms.DecimalField(label="Выкупная цена, руб.", max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    down_payment = forms.DecimalField(label="Первоначальный платёж, руб.", max_digits=18, decimal_places=2, min_value=0, initial=0)
    months = forms.IntegerField(label="Срок рассрочки, мес.", min_value=1, max_value=120, initial=60)
    rate = forms.DecimalField(label="Ставка, % годовых", max_digits=8, decimal_places=4, min_value=0,
                              help_text="1/3 ключевой ставки ЦБ на дату объявления о продаже")
    start = forms.DateField(label="Дата договора / начала рассрочки", widget=DATE_WIDGET)

    def __init__(self, *args, contract, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start"].initial = contract.date_from
        key = reference_values(contract.subsystem, {"key_rate"}, contract.signed_at).get("key_rate")
        if key is not None:
            self.fields["rate"].initial = (key / 3).quantize(Decimal("0.0001"))
        style_fields(self)


class ContractDetailView(ContractView, TemplateView):
    template_name = "property/contract_detail.html"

    def get_contract(self):
        return get_object_or_404(self.contracts_qs().select_related("lessor", "tenant"), pk=self.kwargs["pk"])

    def obligation(self, contract):
        return contract.obligations.select_related("method", "penalty_rule").order_by("pk").first()

    def post(self, request, *args, **kwargs):
        if not self.can("change"):
            raise PermissionDenied
        contract = self.get_contract()
        ob = self.obligation(contract)
        action = request.POST.get("action")
        tab = "main"
        try:
            if action == "activate":
                svc.activate(contract)
                messages.success(request, "Договор переведён в статус «Действует».")
            elif action == "accrue":
                tab = "accruals"
                form = DayForm(request.POST)
                if not form.is_valid() or ob is None:
                    raise svc.ContractError("Укажите дату")
                created = accrue(ob, form.cleaned_data["day"], request.user)
                messages.success(request, f"Начислено периодов: {len(created)}, сумма {sum((a.amount for a in created), Decimal(0))} руб.")
            elif action == "penalty":
                tab = "accruals"
                form = DayForm(request.POST)
                if not form.is_valid() or ob is None:
                    raise svc.ContractError("Укажите дату")
                accrual = accrue_penalty(ob, form.cleaned_data["day"], request.user)
                messages.success(request, f"Пени доначислены: {accrual.amount} руб." if accrual else "Новых пени нет.")
            elif action == "agreement":
                tab = "agreements"
                form = AgreementForm(request.POST, obligation=ob)
                if not form.is_valid():
                    raise svc.ContractError("Заполните номер, даты и описание ДС")
                d = form.cleaned_data
                agreement, adjustments = svc.add_agreement(
                    contract, number=d["number"], signed_at=d["signed_at"], effective_from=d["effective_from"],
                    description=d["description"], params=form.params(), date_to=d["date_to"], user=request.user,
                )
                messages.success(request, f"{agreement} зарегистрировано. Корректировок: {len(adjustments)}.")
            elif action == "terminate":
                form = TerminateForm(request.POST)
                if not form.is_valid():
                    raise svc.ContractError("Укажите дату и основание")
                adjustments = svc.terminate(contract, day=form.cleaned_data["day"], reason=form.cleaned_data["reason"],
                                            user=request.user)
                messages.success(request, f"Договор прекращён. Корректировок начислений: {len(adjustments)}.")
            elif action == "link":
                tab = "links"
                form = LinkForm(request.POST, contract=contract)
                if not form.is_valid():
                    raise svc.ContractError("Выберите договор и вид связи")
                LeaseContractLink.objects.get_or_create(from_contract=contract, **form.cleaned_data)
                messages.success(request, "Связь добавлена.")
            elif action == "schedule":
                tab = "schedule"
                form = ScheduleForm(request.POST, contract=contract)
                if not form.is_valid() or ob is None:
                    raise svc.ContractError("Проверьте параметры рассрочки")
                d = form.cleaned_data
                rows = property_installment.create_schedule(ob, price=d["price"], down_payment=d["down_payment"],
                                                            months=d["months"], rate=d["rate"], start=d["start"],
                                                            user=request.user)
                messages.success(request, f"График сформирован: {len(rows)} платежей.")
            elif action == "early":
                tab = "schedule"
                form = DayForm(request.POST)
                if not form.is_valid() or ob is None:
                    raise svc.ContractError("Укажите дату")
                row = property_installment.early_repayment(ob, form.cleaned_data["day"], request.user)
                messages.success(request, f"Досрочное погашение: долг {row.principal}, проценты {row.interest} руб.")
        except ERRORS as exc:
            messages.error(request, str(exc))
        return redirect(f"{request.path}?tab={tab}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self.get_contract()
        ob = self.obligation(contract)
        today = timezone.localdate()
        accruals = (contract.accruals.select_related("calc", "adjusts", "author")
                    .order_by("period_from", "kind", "pk")) if ob else PropertyAccrual.objects.none()
        penalty_preview = None
        if ob and ob.penalty_rule_id:
            try:
                penalty_preview = compute(ob, today)
            except PenaltyError as exc:
                penalty_preview = {"error": str(exc)}
        can_change = self.can("change") and contract.status in (C.Status.DRAFT, C.Status.ACTIVE)
        is_sale = contract.kind == C.Kind.SALE_INSTALLMENT
        ctx.update(
            contract=contract, page_title=f"Договор {contract.number}", ob=ob,
            tab=self.request.GET.get("tab") or "main",
            items=contract.items.select_related("object"),
            terms=ob.terms.select_related("agreement", "indexation", "author").order_by("valid_from") if ob else [],
            param_labels={s["code"]: s["label"] for s in svc.param_specs(ob.method)} if ob else {},
            accruals=accruals, totals=contract_totals(contract), balance=contract_balance(contract),
            penalty_preview=penalty_preview,
            agreements=contract.agreements.select_related("author"),
            links_out=contract.links_out.select_related("to_contract"),
            links_in=contract.links_in.select_related("from_contract"),
            schedule=ob.schedule.order_by("due_date") if ob else [],
            is_sale=is_sale,
            can_change=can_change, can_any=self.can("change"),
            day_form=DayForm(), penalty_form=DayForm(label="Пени на дату"),
            agreement_form=AgreementForm(obligation=ob) if ob and not is_sale else AgreementForm(),
            terminate_form=TerminateForm(initial={"day": today}), link_form=LinkForm(contract=contract),
            schedule_form=ScheduleForm(contract=contract) if is_sale and ob and not ob.schedule.exists() else None,
            early_form=DayForm(label="Дата досрочного погашения"),
            can_payments=user_can(self.request.user, "P05", "view"),
            can_claims=user_can(self.request.user, "P06", "view"),
            can_claims_create=user_can(self.request.user, "P06", "create"),
            can_documents=user_can(self.request.user, "P07", "view"),
            can_documents_create=user_can(self.request.user, "P07", "create"),
        )
        if ctx["tab"] == "documents" and ctx["can_documents"]:
            from delayu.property.documents import contract_documents

            ctx["linked_documents"] = contract_documents(contract)
        if ctx["tab"] == "payments":
            ctx.update(contract_payments_context(contract))
        if ctx["tab"] == "claims" and ctx["can_claims"]:
            from delayu.property.claims import contract_claims_context

            ctx.update(contract_claims_context(contract))
        return ctx

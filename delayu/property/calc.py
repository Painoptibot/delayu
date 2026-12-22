"""Методики расчёта, справочные параметры, правила пени, массовое начисление, индексация."""

import calendar
import re
from datetime import date, datetime
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.generic import FormView, TemplateView

from delayu.models_property_contracts import (
    CalcMethod,
    CalcParameter,
    CalcParameterValue,
    IndexationRun,
    LeaseContract,
    PenaltyRule,
    PropertyAccrual,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_formula, property_indexation
from delayu.services.property_accrual import accrue_all, recalc_for_parameter
from delayu.services.property_penalty import accrue_penalty_all

PARAM_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*[:—–-]\s*(.+?)\s*$")
DATE_RANGE = re.compile(r"^\s*(\d{2}\.\d{2}\.\d{4})\s*[—–-]\s*(\d{2}\.\d{2}\.\d{4})\s*$")


class CalcView(PropertyView):
    module_code = "P04"


# --- методики ---------------------------------------------------------------------

class MethodForm(forms.ModelForm):
    params_text = forms.CharField(
        label="Параметры договора", required=False, widget=forms.Textarea(attrs={"rows": 4}),
        help_text="По строке: код — наименование. Например: area — Площадь, кв. м",
    )
    kinds = forms.MultipleChoiceField(label="Виды договоров", choices=LeaseContract.Kind.choices, required=False,
                                      widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = CalcMethod
        fields = ["code", "name", "npa", "formula", "date_from", "date_to", "is_active"]
        widgets = {"formula": forms.Textarea(attrs={"rows": 2, "class": "form-control font-monospace"}),
                   "date_from": DATE_WIDGET, "date_to": DATE_WIDGET}
        help_texts = {"formula": "Годовой размер платы. Допустимы + − × / **, сравнения, if … else, min, max, abs, round; "
                                 "десятичная точка. Имена — параметры договора и справочные параметры."}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        if self.instance.pk:
            self.fields["params_text"].initial = "\n".join(f"{p['code']} — {p.get('label', '')}" for p in self.instance.contract_params)
            self.fields["kinds"].initial = self.instance.contract_kinds
        style_fields(self)
        self.fields["kinds"].widget.attrs["class"] = "form-check-input"

    def clean_code(self):
        code = self.cleaned_data["code"]
        if CalcMethod.objects.filter(subsystem=self.subsystem, code=code).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Методика с таким кодом уже есть.")
        return code

    def clean_params_text(self):
        specs = []
        for n, line in enumerate((self.cleaned_data.get("params_text") or "").splitlines(), start=1):
            if not line.strip():
                continue
            match = PARAM_LINE.match(line)
            if not match:
                raise forms.ValidationError(f"Строка {n}: ожидается «код — наименование» (код латиницей).")
            specs.append({"code": match.group(1), "label": match.group(2)})
        return specs

    def clean(self):
        data = super().clean()
        formula = data.get("formula")
        if formula:
            try:
                used = property_formula.names(formula)
            except property_formula.FormulaError as exc:
                self.add_error("formula", str(exc))
                return data
            known = {p["code"] for p in data.get("params_text") or []} | set(
                CalcParameter.objects.filter(subsystem=self.subsystem).values_list("code", flat=True)
            )
            unknown = sorted(used - known)
            if unknown:
                self.add_error("formula", "Неизвестные имена: " + ", ".join(unknown)
                               + ". Добавьте их в параметры договора или в справочник параметров.")
        return data

    def save(self, commit=True):
        method = super().save(commit=False)
        method.subsystem = self.subsystem
        method.contract_params = self.cleaned_data["params_text"]
        method.contract_kinds = self.cleaned_data["kinds"]
        if commit:
            method.save()
        return method


class MethodListView(CalcView, TemplateView):
    template_name = "property/method_list.html"
    page_title = "Методики расчёта"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        ctx.update(
            methods=CalcMethod.objects.filter(subsystem=subsystem).order_by("-is_active", "name"),
            can_create=self.can("create"),
        )
        return ctx


class MethodFormView(CalcView, FormView):
    template_name = "property/method_form.html"
    form_class = MethodForm

    def dispatch(self, request, *args, **kwargs):
        self.required_action = "change" if "pk" in kwargs else "create"
        return super().dispatch(request, *args, **kwargs)

    def get_method(self):
        pk = self.kwargs.get("pk")
        return get_object_or_404(CalcMethod, subsystem=self.get_subsystem(), pk=pk) if pk else None

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        if self.get_method():
            kwargs["instance"] = self.get_method()
        return kwargs

    def form_valid(self, form):
        if self.request.POST.get("action") == "test":
            return self.render_to_response(self.get_context_data(form=form, test=self._test(form)))
        method = form.save()
        messages.success(self.request, f"Методика «{method.name}» сохранена.")
        return redirect("property-methods")

    def _test(self, form):
        formula = form.cleaned_data["formula"]
        day = timezone.localdate()
        names = sorted(property_formula.names(formula))
        values, rows = {}, []
        refs = {p.code: p for p in CalcParameter.objects.filter(subsystem=self.get_subsystem(), code__in=names)}
        for name in names:
            raw = (self.request.POST.get(f"t_{name}") or "").replace(",", ".").strip()
            source = "введено"
            if raw:
                values[name] = Decimal(raw)
            elif name in refs:
                current = refs[name].values.filter(valid_from__lte=day).order_by("-valid_from").first()
                if current is not None:
                    values[name] = current.value
                    source = f"справочник на {day:%d.%m.%Y}"
            rows.append({"name": name, "value": values.get(name), "source": source if name in values else "не задано", "raw": raw})
        try:
            annual = property_formula.evaluate(formula, values)
            return {"rows": rows, "annual": annual.quantize(Decimal("0.01")), "month": (annual / 12).quantize(Decimal("0.01"))}
        except property_formula.FormulaError as exc:
            return {"rows": rows, "error": str(exc)}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        method = self.get_method()
        ctx.update(method=method, page_title=f"Методика «{method.name}»" if method else "Новая методика",
                   references=CalcParameter.objects.filter(subsystem=self.get_subsystem()).order_by("code"))
        return ctx


# --- справочные параметры ------------------------------------------------------------

class ParameterForm(forms.ModelForm):
    class Meta:
        model = CalcParameter
        fields = ["code", "name", "unit", "npa"]

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        style_fields(self)

    def clean_code(self):
        code = self.cleaned_data["code"]
        if CalcParameter.objects.filter(subsystem=self.subsystem, code=code).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Параметр с таким кодом уже есть.")
        return code


class ValueForm(forms.ModelForm):
    recalc = forms.BooleanField(label="Пересчитать начисленные периоды договоров", required=False, initial=True)

    class Meta:
        model = CalcParameterValue
        fields = ["parameter", "valid_from", "value", "npa"]
        widgets = {"valid_from": DATE_WIDGET}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parameter"].queryset = CalcParameter.objects.filter(subsystem=subsystem).order_by("code")
        style_fields(self)

    def clean(self):
        data = super().clean()
        if data.get("parameter") and data.get("valid_from") and CalcParameterValue.objects.filter(
            parameter=data["parameter"], valid_from=data["valid_from"]
        ).exists():
            self.add_error("valid_from", "Значение на эту дату уже задано.")
        return data


class ParameterListView(CalcView, TemplateView):
    template_name = "property/parameter_list.html"
    page_title = "Справочные параметры"

    def post(self, request, *args, **kwargs):
        if not self.can("change"):
            raise PermissionDenied
        subsystem = self.get_subsystem()
        if request.POST.get("action") == "parameter":
            form = ParameterForm(request.POST, subsystem=subsystem, prefix="p")
            if form.is_valid():
                param = form.save(commit=False)
                param.subsystem = subsystem
                param.save()
                messages.success(request, f"Параметр «{param.code}» добавлен.")
                return redirect("property-parameters")
            return self.render_to_response(self.get_context_data(param_form=form))
        form = ValueForm(request.POST, subsystem=subsystem, prefix="v")
        if form.is_valid():
            value = form.save()
            text = f"Значение «{value.parameter.code}» с {value.valid_from:%d.%m.%Y}: {value.value}."
            if form.cleaned_data["recalc"] and value.valid_from <= timezone.localdate():
                adjustments = recalc_for_parameter(subsystem, value.parameter.code, value.valid_from, request.user)
                text += f" Корректировок начислений: {len(adjustments)}."
            messages.success(request, text)
            return redirect("property-parameters")
        return self.render_to_response(self.get_context_data(value_form=form))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        today = timezone.localdate()
        params = []
        for p in CalcParameter.objects.filter(subsystem=subsystem).prefetch_related("values").order_by("code"):
            values = sorted(p.values.all(), key=lambda v: v.valid_from, reverse=True)
            current = next((v for v in values if v.valid_from <= today), None)
            params.append({"param": p, "current": current, "values": values})
        ctx.update(
            params=params, can_change=self.can("change"),
            param_form=kwargs.get("param_form") or ParameterForm(subsystem=subsystem, prefix="p"),
            value_form=kwargs.get("value_form") or ValueForm(subsystem=subsystem, prefix="v", initial={"valid_from": today}),
        )
        return ctx


# --- правила пени -------------------------------------------------------------------------

class PenaltyRuleForm(forms.ModelForm):
    moratoriums_text = forms.CharField(
        label="Периоды моратория", required=False, widget=forms.Textarea(attrs={"rows": 3}),
        help_text="По строке: дд.мм.гггг — дд.мм.гггг (вторая дата — первый день после моратория)",
    )

    class Meta:
        model = PenaltyRule
        fields = ["code", "name", "kind", "value", "grace_days"]

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        if self.instance.pk:
            self.fields["moratoriums_text"].initial = "\n".join(
                f"{date.fromisoformat(a):%d.%m.%Y} — {date.fromisoformat(b):%d.%m.%Y}" for a, b in self.instance.moratoriums
            )
        style_fields(self)

    def clean_code(self):
        code = self.cleaned_data["code"]
        if PenaltyRule.objects.filter(subsystem=self.subsystem, code=code).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Правило с таким кодом уже есть.")
        return code

    def clean_value(self):
        value = self.cleaned_data["value"]
        if value <= 0:
            raise forms.ValidationError("Значение должно быть больше нуля.")
        return value

    def clean_moratoriums_text(self):
        ranges = []
        for n, line in enumerate((self.cleaned_data.get("moratoriums_text") or "").splitlines(), start=1):
            if not line.strip():
                continue
            match = DATE_RANGE.match(line)
            if not match:
                raise forms.ValidationError(f"Строка {n}: ожидается «дд.мм.гггг — дд.мм.гггг».")
            start, end = (datetime.strptime(x, "%d.%m.%Y").date() for x in match.groups())  # noqa: DTZ007
            if end <= start:
                raise forms.ValidationError(f"Строка {n}: окончание раньше начала.")
            ranges.append([start.isoformat(), end.isoformat()])
        return ranges

    def save(self, commit=True):
        rule = super().save(commit=False)
        rule.subsystem = self.subsystem
        rule.moratoriums = self.cleaned_data["moratoriums_text"]
        if commit:
            rule.save()
        return rule


class PenaltyRuleListView(CalcView, TemplateView):
    template_name = "property/penalty_rules.html"
    page_title = "Правила начисления пени"

    def get_rule(self):
        pk = self.request.GET.get("edit") or self.request.POST.get("pk")
        if pk and str(pk).isdigit():
            return get_object_or_404(PenaltyRule, subsystem=self.get_subsystem(), pk=pk)
        return None

    def post(self, request, *args, **kwargs):
        if not self.can("change"):
            raise PermissionDenied
        form = PenaltyRuleForm(request.POST, subsystem=self.get_subsystem(), instance=self.get_rule())
        if form.is_valid():
            rule = form.save()
            messages.success(request, f"Правило «{rule.name}» сохранено.")
            return redirect("property-penalty-rules")
        return self.render_to_response(self.get_context_data(form=form))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        rule = self.get_rule()
        ctx.update(
            rules=PenaltyRule.objects.filter(subsystem=self.get_subsystem()).order_by("name"),
            form=kwargs.get("form") or PenaltyRuleForm(subsystem=self.get_subsystem(), instance=rule),
            editing=rule, can_change=self.can("change"),
        )
        return ctx


# --- массовое начисление ----------------------------------------------------------------

class AccrualRunForm(forms.Form):
    period = forms.CharField(label="Месяц", widget=forms.DateInput(attrs={"type": "month"}))
    penalty = forms.BooleanField(label="Начислить пени на конец месяца", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["period"].initial = timezone.localdate().strftime("%Y-%m")
        style_fields(self)

    def clean_period(self):
        try:
            year, month = (int(x) for x in self.cleaned_data["period"].split("-"))
            return date(year, month, calendar.monthrange(year, month)[1])
        except ValueError as exc:
            raise forms.ValidationError("Укажите месяц.") from exc


class AccrualRunView(CalcView, TemplateView):
    template_name = "property/accrual_run.html"
    page_title = "Начисления"

    def post(self, request, *args, **kwargs):
        if not self.can("change"):
            raise PermissionDenied
        form = AccrualRunForm(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        until = form.cleaned_data["period"]
        subsystem = self.get_subsystem()
        stats = accrue_all(subsystem, until, request.user)
        result = {"until": until, "stats": stats}
        if form.cleaned_data["penalty"]:
            result["penalty"] = accrue_penalty_all(subsystem, until, request.user)
        return self.render_to_response(self.get_context_data(form=form, result=result))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        months = (
            PropertyAccrual.objects.filter(contract__subsystem=subsystem)
            .annotate(month=TruncMonth("period_from")).values("month", "kind")
            .annotate(total=Sum("amount")).order_by("-month")
        )
        table = {}
        for row in months:
            table.setdefault(row["month"], {k: Decimal(0) for k in PropertyAccrual.Kind.values})[row["kind"]] = row["total"]
        ctx.update(
            form=kwargs.get("form") or AccrualRunForm(), result=kwargs.get("result"),
            months=sorted(table.items(), reverse=True)[:24], kinds=PropertyAccrual.Kind.choices,
            can_change=self.can("change"),
        )
        return ctx


# --- индексация -----------------------------------------------------------------------------

class IndexationForm(forms.Form):
    param_code = forms.CharField(label="Параметр договора", max_length=64, initial="annual_amount",
                                 help_text="Код параметра из условий договора, например annual_amount")
    coefficient = forms.DecimalField(label="Коэффициент", max_digits=10, decimal_places=6, min_value=Decimal("0.000001"),
                                     help_text="Например 1.045 — индексация на 4,5 %")
    effective_from = forms.DateField(label="Индексация с", widget=DATE_WIDGET)
    contract_kind = forms.ChoiceField(label="Вид договоров", required=False, choices=[("", "Все"), *LeaseContract.Kind.choices])
    method = forms.ModelChoiceField(label="Методика", required=False, queryset=CalcMethod.objects.none())
    note = forms.CharField(label="Основание (НПА)", max_length=512, required=False)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["method"].queryset = CalcMethod.objects.filter(subsystem=subsystem)
        style_fields(self)

    def filters(self):
        d = self.cleaned_data
        return {k: v for k, v in {"contract_kind": d["contract_kind"], "method_id": d["method"].pk if d["method"] else None}.items() if v}


class IndexationView(CalcView, TemplateView):
    template_name = "property/indexation.html"
    page_title = "Индексация"

    def post(self, request, *args, **kwargs):
        if not self.can("change"):
            raise PermissionDenied
        subsystem = self.get_subsystem()
        if request.POST.get("action") == "rollback":
            run = get_object_or_404(IndexationRun, subsystem=subsystem, pk=request.POST.get("run"))
            try:
                count = property_indexation.rollback(run, request.user)
                messages.success(request, f"Индексация отменена, пересчитано обязательств: {count}.")
            except property_indexation.IndexationError as exc:
                messages.error(request, str(exc))
            return redirect("property-indexation")
        form = IndexationForm(request.POST, subsystem=subsystem)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        d = form.cleaned_data
        args = {"param_code": d["param_code"], "coefficient": d["coefficient"], "effective_from": d["effective_from"],
                "filters": form.filters()}
        if request.POST.get("action") == "apply":
            run = property_indexation.apply(subsystem, user=request.user, note=d["note"], **args)
            applied = sum(1 for i in run.items if "skipped" not in i)
            messages.success(request, f"Проиндексировано обязательств: {applied}, пропущено: {len(run.items) - applied}.")
            return redirect("property-indexation")
        rows = property_indexation.preview(subsystem, **args)
        return self.render_to_response(self.get_context_data(form=form, preview=rows))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        ctx.update(
            form=kwargs.get("form") or IndexationForm(subsystem=subsystem),
            preview=kwargs.get("preview"),
            runs=IndexationRun.objects.filter(subsystem=subsystem).select_related("author").order_by("-created_at")[:50],
            can_change=self.can("change"),
        )
        return ctx

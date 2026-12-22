"""Решения по имуществу (P13): реестр решений, карточка, состав, согласование, подписание, исполнение."""

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_casework import PropertyDecision, PropertyDecisionItem
from delayu.property.casework import (
    CaseworkView,
    ObjectRefField,
    document_response,
    history,
    search,
    staff_qs,
    subjects_qs,
    xlsx_response,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.services import property_decisions as svc

D = PropertyDecision


class DecisionForm(forms.ModelForm):
    class Meta:
        model = D
        fields = ["kind", "act_kind", "title", "applicant", "application_date", "recipient", "due_date", "issuer",
                  "assignee", "notes"]
        widgets = {"application_date": DATE_WIDGET, "due_date": DATE_WIDGET, "notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("applicant", "recipient"):
            self.fields[name].queryset = subjects_qs(subsystem)
        self.fields["assignee"].queryset = staff_qs(subsystem)
        if self.instance.pk and self.instance.status != D.Status.DRAFT:
            self.fields["kind"].disabled = True
        style_fields(self)


class ItemForm(forms.Form):
    object = ObjectRefField(required=False)
    description = forms.CharField(label="Описание ЗУ (если не в реестре)", max_length=512, required=False)
    cadastral_number = forms.CharField(label="Кадастровый номер / квартал", max_length=64, required=False)
    area = forms.DecimalField(label="Площадь, кв. м", max_digits=14, decimal_places=2, required=False)
    new_value = forms.CharField(label="Новое значение (ВРИ)", max_length=512, required=False)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object"].subsystem = subsystem
        style_fields(self)


class SignForm(forms.Form):
    act_number = forms.CharField(label="Номер акта", max_length=64)
    act_date = forms.DateField(label="Дата акта", widget=DATE_WIDGET)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["act_date"].initial = timezone.localdate()
        style_fields(self)


class DayForm(forms.Form):
    day = forms.DateField(label="Дата исполнения", widget=DATE_WIDGET)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["day"].initial = timezone.localdate()
        style_fields(self)


class DecisionView(CaseworkView):
    module_code = "P13"

    def decisions_qs(self):
        return D.objects.filter(subsystem=self.get_subsystem())


class DecisionListView(DecisionView, ListView):
    template_name = "property/decision_list.html"
    context_object_name = "decisions"
    paginate_by = 50
    page_title = "Решения по имуществу"

    def get_queryset(self):
        qs = self.decisions_qs().select_related("recipient", "assignee")
        p = self.request.GET
        if p.get("status") in D.Status.values:
            qs = qs.filter(status=p["status"])
        if p.get("kind") in D.Kind.values:
            qs = qs.filter(kind=p["kind"])
        if p.get("filter") == "overdue":
            qs = qs.filter(status__in=(D.Status.DRAFT, D.Status.APPROVAL), due_date__lt=timezone.localdate())
        elif p.get("filter") == "mine":
            qs = qs.filter(assignee=self.request.user)
        return search(qs, p.get("q"), "number", "title", "act_number", "recipient__name", "items__object__reg_number",
                      "items__cadastral_number").distinct()

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.decisions_xlsx(self.get_queryset()), "resheniya.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(summary=svc.summary(self.get_subsystem()), filters=self.request.GET, statuses=D.Status.choices,
                   kinds=D.Kind.choices, query_string=self.query_string(), can_create=self.can("create"))
        return ctx


class DecisionFormView(DecisionView, FormView):
    template_name = "property/casework_form.html"
    form_class = DecisionForm

    def dispatch(self, request, *args, **kwargs):
        self.required_action = "change" if "pk" in kwargs else "create"
        return super().dispatch(request, *args, **kwargs)

    def get_decision(self):
        if not hasattr(self, "decision"):
            pk = self.kwargs.get("pk")
            self.decision = get_object_or_404(self.decisions_qs(), pk=pk) if pk else None
        return self.decision

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        if self.get_decision():
            kwargs["instance"] = self.get_decision()
        return kwargs

    def form_valid(self, form):
        decision = self.get_decision()
        if decision:
            if decision.status in (D.Status.EXECUTED, D.Status.CANCELLED):
                messages.error(self.request, "Исполненное или отменённое решение не редактируется.")
                return redirect("property-decision-detail", pk=decision.pk)
            form.save()
            messages.success(self.request, "Решение сохранено.")
        else:
            decision = svc.create(self.get_subsystem(), user=self.request.user, **form.cleaned_data)
            messages.success(self.request, f"Зарегистрирован проект решения {decision.number}.")
        return redirect("property-decision-detail", pk=decision.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        decision = self.get_decision()
        ctx.update(page_title=f"Решение {decision.number}" if decision else "Новое решение",
                   back_url=reverse("property-decision-detail", args=[decision.pk]) if decision
                   else reverse("property-decisions"))
        return ctx


class DecisionDetailView(DecisionView, TemplateView):
    template_name = "property/decision_detail.html"

    def get_decision(self):
        return get_object_or_404(self.decisions_qs().select_related("recipient", "applicant", "basis", "assignee"),
                                 pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        decision = self.get_decision()
        action = request.POST.get("action")
        self.require("delete" if action in ("sign", "execute", "cancel") else "change")
        user = request.user
        try:
            if action == "add_item":
                form = ItemForm(request.POST, subsystem=self.get_subsystem())
                if not form.is_valid():
                    raise svc.DecisionError("; ".join(e for errs in form.errors.values() for e in errs))
                data = form.cleaned_data
                svc.add_item(decision, obj=data.pop("object"), **data)
                messages.success(request, "Пункт добавлен.")
            elif action == "remove_item":
                svc.remove_item(get_object_or_404(PropertyDecisionItem, pk=request.POST.get("item"), decision=decision))
                messages.success(request, "Пункт удалён.")
            elif action == "submit":
                svc.submit(decision, user=user, note=request.POST.get("note", ""))
                messages.success(request, "Решение направлено на согласование.")
            elif action == "return":
                svc.return_to_draft(decision, user=user, note=request.POST.get("note", ""))
                messages.success(request, "Решение возвращено на доработку.")
            elif action == "sign":
                form = SignForm(request.POST)
                if not form.is_valid():
                    raise svc.DecisionError("Укажите номер и дату акта")
                svc.sign(decision, user=user, **form.cleaned_data)
                messages.success(request, "Решение подписано, документ-основание создан.")
            elif action == "execute":
                form = DayForm(request.POST)
                if not form.is_valid():
                    raise svc.DecisionError("Укажите дату исполнения")
                svc.execute(decision, day=form.cleaned_data["day"], user=user)
                messages.success(request, "Решение исполнено: изменения внесены в реестр.")
            elif action == "cancel":
                svc.cancel(decision, user=user, note=request.POST.get("note", "").strip())
                messages.success(request, "Решение отменено.")
            elif action == "document":
                return document_response(svc.generate(decision, user))
        except svc.DecisionError as exc:
            messages.error(request, str(exc))
        return redirect("property-decision-detail", pk=decision.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        decision = self.get_decision()
        S = D.Status
        editable = decision.status in (S.DRAFT, S.APPROVAL)
        ctx.update(
            decision=decision,
            page_title=f"Решение {decision.number}",
            items=decision.items.select_related("object"),
            events=history(decision),
            effect=svc.EFFECT.get(decision.kind, "Решение фиксируется без изменения реестра"),
            needs_object=decision.kind in svc.NEEDS_OBJECT,
            needs_new_value=decision.kind == D.Kind.LAND_PERMITTED_USE,
            item_form=ItemForm(subsystem=self.get_subsystem()) if editable else None,
            sign_form=SignForm(),
            day_form=DayForm(),
            can_change=self.can("change") and editable,
            can_approve=self.can("delete"),
            flow=[(code, label, list(S.values).index(code) <= list(S.values).index(decision.status))
                  for code, label in S.choices if code != S.CANCELLED],
        )
        return ctx

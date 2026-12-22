"""P16. Обращения и муниципальные услуги: реестр, карточка, ответ, выписка, проект решения, приём с ЕПГУ."""

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_contracts import LeaseContract
from delayu.models_property_requests import PropertyAppeal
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
from delayu.services import property_appeals as svc

Ap = PropertyAppeal


class AppealForm(forms.ModelForm):
    object = ObjectRefField(required=False)
    contract_number = forms.CharField(label="Номер договора", max_length=64, required=False)

    class Meta:
        model = Ap
        fields = ["channel", "kind", "received_at", "applicant", "applicant_name", "applicant_contact", "cadastral_number",
                  "summary", "epgu_number", "assignee"]
        widgets = {"received_at": DATE_WIDGET, "summary": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.fields["object"].subsystem = subsystem
        self.fields["applicant"].queryset = subjects_qs(subsystem)
        self.fields["applicant"].help_text = "Если заявителя нет в справочнике — заполните «Заявитель» и контакты."
        self.fields["assignee"].queryset = staff_qs(subsystem)
        self.fields["received_at"].initial = timezone.localdate()
        self.order_fields(["channel", "kind", "received_at", "epgu_number", "applicant", "applicant_name", "applicant_contact",
                           "object", "cadastral_number", "contract_number", "summary", "assignee"])
        style_fields(self)

    def clean_contract_number(self):
        number = self.cleaned_data["contract_number"].strip()
        if not number:
            return None
        contract = LeaseContract.objects.filter(subsystem=self.subsystem, number=number).first()
        if contract is None:
            raise forms.ValidationError("Договор не найден.")
        return contract


class AppealsView(CaseworkView):
    module_code = "P16"

    def appeals_qs(self):
        return Ap.objects.filter(subsystem=self.get_subsystem())


class AppealListView(AppealsView, ListView):
    template_name = "property/appeal_list.html"
    context_object_name = "appeals"
    paginate_by = 50
    page_title = "Обращения и услуги"

    def get_queryset(self):
        qs = self.appeals_qs().select_related("applicant", "object", "assignee")
        p = self.request.GET
        for name, choices in (("status", Ap.Status), ("kind", Ap.Kind), ("channel", Ap.Channel)):
            if p.get(name) in choices.values:
                qs = qs.filter(**{name: p[name]})
        today = timezone.localdate()
        if p.get("filter") == "overdue":
            qs = qs.filter(status__in=svc.OPEN, deadline__lt=today)
        elif p.get("filter") == "open":
            qs = qs.filter(status__in=svc.OPEN)
        elif p.get("filter") == "mine":
            qs = qs.filter(assignee=self.request.user, status__in=svc.OPEN)
        return search(qs, p.get("q"), "number", "epgu_number", "applicant_name", "applicant__name", "applicant__inn",
                      "cadastral_number", "object__reg_number", "summary")

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.appeals_xlsx(self.get_queryset()), "obrashcheniya.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("create")
        kind = request.POST.get("kind")
        if kind not in Ap.Kind.values:
            kind = Ap.Kind.EXTRACT
        name = request.POST.get("applicant_name", "").strip() or "Заявитель ЕПГУ"
        try:
            appeal = svc.epgu_inbox(self.get_subsystem(), kind=kind, applicant_name=name, user=request.user,
                                    summary=request.POST.get("summary", "").strip() or "Заявление подано через ЕПГУ",
                                    cadastral_number=request.POST.get("cadastral_number", "").strip())
        except svc.AppealError as exc:
            messages.error(request, str(exc))
            return redirect("property-appeals")
        messages.success(request, f"Принято заявление ЕПГУ № {appeal.epgu_number}, зарегистрировано как {appeal.number}.")
        return redirect("property-appeal-detail", pk=appeal.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(summary=svc.summary(self.get_subsystem()), filters=self.request.GET, statuses=Ap.Status.choices,
                   kinds=Ap.Kind.choices, channels=Ap.Channel.choices, query_string=self.query_string(),
                   can_create=self.can("create"), today=timezone.localdate())
        return ctx


class AppealFormView(AppealsView, FormView):
    template_name = "property/casework_form.html"
    form_class = AppealForm
    required_action = "create"
    page_title = "Регистрация обращения"

    PREFILL = ("kind", "channel", "applicant", "applicant_name", "applicant_contact", "object", "cadastral_number",
               "contract_number", "summary", "epgu_number")

    def get_initial(self):
        initial = super().get_initial()
        g = self.request.GET
        initial.update({k: g[k][:1500] for k in self.PREFILL if g.get(k)})
        return initial

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        return kwargs

    def form_valid(self, form):
        data = dict(form.cleaned_data)
        data["contract"] = data.pop("contract_number")
        data = {k: v for k, v in data.items() if v not in (None, "")}
        try:
            appeal = svc.register(self.get_subsystem(), user=self.request.user, **data)
        except svc.AppealError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Зарегистрировано обращение {appeal.number}, срок ответа {appeal.deadline:%d.%m.%Y}.")
        return redirect("property-appeal-detail", pk=appeal.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-appeals")
        if self.request.GET.get("summary"):
            ctx["form_note"] = "Поля заполнены по разбору входящего документа — проверьте перед регистрацией."
        return ctx


class AppealDetailView(AppealsView, TemplateView):
    template_name = "property/appeal_detail.html"

    def get_appeal(self):
        return get_object_or_404(
            self.appeals_qs().select_related("applicant", "object", "contract", "assignee", "decision", "extract",
                                             "answer_document"),
            pk=self.kwargs["pk"],
        )

    def get(self, request, *args, **kwargs):
        appeal = self.get_appeal()
        if request.GET.get("export") == "answer" and appeal.answer_document_id:
            return document_response(appeal.answer_document)
        if request.GET.get("export") == "extract" and appeal.extract_id and appeal.extract.document_id:
            return document_response(appeal.extract.document)
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        appeal = self.get_appeal()
        action = request.POST.get("action")
        self.require("change")
        user = request.user
        day = parse_date(request.POST.get("day") or "") or timezone.localdate()
        try:
            if action == "take":
                svc.take(appeal, user=user)
            elif action == "suspend":
                until = parse_date(request.POST.get("until") or "")
                if until is None:
                    raise svc.AppealError("Укажите дату, до которой приостановлено")
                svc.suspend(appeal, until=until, reason=request.POST.get("reason", "").strip(), user=user)
            elif action == "resume":
                svc.resume(appeal, user=user)
            elif action == "answer":
                svc.answer(appeal, text=request.POST.get("text", "").strip(), day=day, user=user,
                           refuse=request.POST.get("refuse") == "1", with_extract=request.POST.get("extract") == "1")
            elif action == "withdraw":
                svc.withdraw(appeal, user=user, note=request.POST.get("note", "").strip())
            elif action == "decision":
                decision = svc.to_decision(appeal, user=user)
                messages.success(request, f"Создан проект решения {decision.number}.")
                return redirect("property-decision-detail", pk=decision.pk)
            messages.success(request, "Сохранено.")
        except svc.AppealError as exc:
            messages.error(request, str(exc))
        return redirect("property-appeal-detail", pk=appeal.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        appeal = self.get_appeal()
        today = timezone.localdate()
        ctx.update(
            appeal=appeal, page_title=f"Обращение {appeal.number}", events=history(appeal), today=today,
            is_open=appeal.status in svc.OPEN, overdue=appeal.status in svc.OPEN and appeal.deadline < today,
            can_decision=appeal.kind in svc.DECISION_KIND and not appeal.decision_id,
            can_change=self.can("change"),
        )
        return ctx

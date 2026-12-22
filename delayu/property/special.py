"""P19. Особый учёт имущества: бесхозяйное, выморочное, брошенное, обращённое по решению суда."""

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_special import SpecialCase
from delayu.property.casework import (
    CaseworkView,
    history,
    search,
    staff_qs,
    subjects_qs,
    xlsx_response,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.services import property_special as svc

C = SpecialCase


class CaseForm(forms.ModelForm):
    class Meta:
        model = C
        fields = ["kind", "object_kind", "linear", "name", "cadastral_number", "address", "area", "identified_at", "source",
                  "owner", "death_date", "assignee"]
        widgets = {"identified_at": DATE_WIDGET, "death_date": DATE_WIDGET}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["owner"].queryset = subjects_qs(subsystem)
        self.fields["owner"].help_text = "Для выморочного имущества — наследодатель; дата смерти подтянется из ЕГР ЗАГС."
        self.fields["assignee"].queryset = staff_qs(subsystem)
        self.fields["identified_at"].initial = timezone.localdate()
        style_fields(self)


class SpecialView(CaseworkView):
    module_code = "P19"

    def cases_qs(self):
        return C.objects.filter(subsystem=self.get_subsystem())


class CaseListView(SpecialView, ListView):
    template_name = "property/special_list.html"
    context_object_name = "cases"
    paginate_by = 50
    page_title = "Особый учёт имущества"

    def get_queryset(self):
        qs = self.cases_qs().select_related("object", "owner", "assignee")
        p = self.request.GET
        for name, choices in (("status", C.Status), ("kind", C.Kind)):
            if p.get(name) in choices.values:
                qs = qs.filter(**{name: p[name]})
        if p.get("filter") == "due":
            qs = qs.filter(pk__in=[c.pk for c in svc.due_claims(self.get_subsystem())])
        elif p.get("filter") == "open":
            qs = qs.filter(status__in=svc.OPEN)
        return search(qs, p.get("q"), "number", "name", "cadastral_number", "address", "owner__name")

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.cases_xlsx(self.get_queryset()), "osobyi_uchet.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(summary=svc.summary(self.get_subsystem()), filters=self.request.GET, statuses=C.Status.choices,
                   kinds=C.Kind.choices, query_string=self.query_string(), can_create=self.can("create"))
        return ctx


class CaseFormView(SpecialView, FormView):
    template_name = "property/casework_form.html"
    form_class = CaseForm
    required_action = "create"
    page_title = "Новое дело особого учёта"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        return kwargs

    def form_valid(self, form):
        data = {k: v for k, v in form.cleaned_data.items() if v not in (None, "")}
        try:
            case = svc.open_case(self.get_subsystem(), user=self.request.user, **data)
        except svc.SpecialError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Открыто дело {case.number}.")
        return redirect("property-special-detail", pk=case.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-special")
        return ctx


class CaseDetailView(SpecialView, TemplateView):
    template_name = "property/special_detail.html"

    def get_case(self):
        return get_object_or_404(self.cases_qs().select_related("object", "owner", "assignee"), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        case = self.get_case()
        action = request.POST.get("action")
        self.require("delete" if action in ("include", "close") else "change")
        day = parse_date(request.POST.get("day") or "") or timezone.localdate()
        p, user = request.POST, request.user
        try:
            if action == "account":
                svc.account(case, day=day, number=p.get("number", "").strip(), user=user)
            elif action == "claim":
                svc.file_claim(case, day=day, court=p.get("court", "").strip(), court_case=p.get("court_case", "").strip(),
                               user=user)
            elif action == "decision":
                svc.court_decision(case, day=day, user=user)
            elif action == "inheritance":
                svc.open_inheritance(case, notary=p.get("notary", "").strip(), inheritance_case=p.get("case", "").strip(),
                                     day=day, user=user)
            elif action == "certificate":
                svc.certificate(case, number=p.get("number", "").strip(), day=day, user=user)
            elif action == "include":
                obj = svc.include(case, day=day, right_number=p.get("number", "").strip(), user=user)
                messages.success(request, f"Объект включён в реестр: {obj.reg_number}.")
                return redirect("property-special-detail", pk=case.pk)
            elif action == "close":
                svc.close(case, reason=p.get("reason", "").strip(), day=day, user=user)
            messages.success(request, "Сохранено.")
        except svc.SpecialError as exc:
            messages.error(request, str(exc))
        return redirect("property-special-detail", pk=case.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        case = self.get_case()
        ctx.update(case=case, page_title=f"Дело {case.number}", events=history(case), today=timezone.localdate(),
                   claim_from=svc.claim_allowed_from(case), certificate_from=svc.certificate_allowed_from(case),
                   is_open=case.status in svc.OPEN, movable=case.object_kind in svc.MOVABLE_KINDS,
                   can_change=self.can("change"), can_manage=self.can("delete"))
        return ctx

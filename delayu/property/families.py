"""P20. Земли многодетным семьям: очередь, фонд участков, предложение, предоставление или выплата."""

from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_special import LandOffer, LargeFamily
from delayu.property.casework import (
    CaseworkView,
    find_object,
    history,
    search,
    xlsx_response,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.services import property_families as svc

F = LargeFamily


class FamilyForm(forms.ModelForm):
    class Meta:
        model = F
        fields = ["applicant", "snils", "address", "phone", "children", "purpose", "applied_at", "decision_number"]
        widgets = {"applied_at": DATE_WIDGET}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["applied_at"].initial = timezone.localdate()
        style_fields(self)


class FamiliesView(CaseworkView):
    module_code = "P20"

    def families_qs(self):
        return F.objects.filter(subsystem=self.get_subsystem())


class QueueView(FamiliesView, ListView):
    template_name = "property/families_list.html"
    context_object_name = "families"
    paginate_by = 50
    page_title = "Земли многодетным семьям"

    def get_queryset(self):
        qs = self.families_qs().select_related("plot")
        p = self.request.GET
        status = p.get("status", F.Status.QUEUED)
        if status in F.Status.values:
            qs = qs.filter(status=status)
        if p.get("purpose") in F.Purpose.values:
            qs = qs.filter(purpose=p["purpose"])
        return search(qs, p.get("q"), "applicant", "snils", "address")

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.queue_xlsx(self.get_queryset()), "ochered_mnogodetnyh.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("change")
        obj = find_object(self.get_subsystem(), request.POST.get("plot", ""))
        if obj is None:
            messages.error(request, "Участок не найден в реестре.")
        else:
            try:
                svc.add_to_fund(obj, day=timezone.localdate(), user=request.user)
                messages.success(request, f"Участок {obj.reg_number} включён в фонд.")
            except svc.FamilyError as exc:
                messages.error(request, str(exc))
        return redirect("property-families")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        ctx.update(summary=svc.summary(subsystem), fund=svc.fund(subsystem)[:50], filters=self.request.GET,
                   current=self.request.GET.get("status", F.Status.QUEUED), statuses=F.Status.choices,
                   purposes=F.Purpose.choices, query_string=self.query_string(), can_create=self.can("create"),
                   can_change=self.can("change"))
        return ctx


class FamilyFormView(FamiliesView, FormView):
    template_name = "property/casework_form.html"
    form_class = FamilyForm
    required_action = "create"
    page_title = "Постановка на учёт"

    def form_valid(self, form):
        try:
            family = svc.register(self.get_subsystem(), user=self.request.user, **form.cleaned_data)
        except svc.FamilyError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Семья принята на учёт, номер в очереди {family.queue_number}.")
        return redirect("property-family-detail", pk=family.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-families")
        return ctx


class FamilyDetailView(FamiliesView, TemplateView):
    template_name = "property/family_detail.html"

    def get_family(self):
        return get_object_or_404(self.families_qs().select_related("plot"), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        family = self.get_family()
        action = request.POST.get("action")
        self.require("delete" if action in ("allot", "remove", "payment") else "change")
        day = parse_date(request.POST.get("day") or "") or timezone.localdate()
        p, user = request.POST, request.user
        try:
            if action == "offer":
                plot = find_object(family.subsystem, p.get("plot", ""))
                if plot is None:
                    raise svc.FamilyError("Участок не найден в реестре")
                svc.offer(family, plot, day=day, user=user)
            elif action in ("accept", "decline"):
                proposal = get_object_or_404(LandOffer, family=family, pk=p.get("offer") or 0)
                svc.answer(proposal, accepted=action == "accept", day=day, user=user)
            elif action == "allot":
                proposal = get_object_or_404(LandOffer, family=family, pk=p.get("offer") or 0)
                svc.allot(proposal, day=day, act_number=p.get("number", "").strip(), user=user)
            elif action == "payment":
                try:
                    amount = Decimal(p.get("amount") or "0")
                except InvalidOperation as exc:
                    raise svc.FamilyError("Сумма указана неверно") from exc
                svc.choose_payment(family, amount=amount, day=day, user=user)
            elif action == "remove":
                svc.remove(family, reason=p.get("reason", "").strip(), day=day, user=user)
            messages.success(request, "Сохранено.")
        except svc.FamilyError as exc:
            messages.error(request, str(exc))
        return redirect("property-family-detail", pk=family.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        family = self.get_family()
        ctx.update(family=family, page_title=f"Семья № {family.queue_number}", events=history(family),
                   offers=family.offers.select_related("plot"), today=timezone.localdate(),
                   fund=svc.fund(family.subsystem)[:20], first=svc.next_in_queue(family.subsystem, family.purpose),
                   can_change=self.can("change"), can_manage=self.can("delete"))
        return ctx

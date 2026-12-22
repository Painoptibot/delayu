"""P15. Контроль использования: мероприятия, акты, нарушения, предписания, план на год."""

from django import forms
from django.contrib import messages
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_contracts import LeaseContract
from delayu.models_property_control import ControlEvent, ControlViolation
from delayu.property.casework import (
    CaseworkView,
    ObjectRefField,
    docx_response,
    history,
    search,
    staff_qs,
    subjects_qs,
    xlsx_response,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.services import property_control as svc
from delayu.services import property_templates as pt

E, V = ControlEvent, ControlViolation


class EventForm(forms.ModelForm):
    object = ObjectRefField(required=False)
    contract_number = forms.CharField(label="Номер договора", max_length=64, required=False)

    class Meta:
        model = E
        fields = ["scope", "kind", "planned", "basis", "cadastral_number", "address", "subject", "date_from", "date_to",
                  "assignee"]
        widgets = {"date_from": DATE_WIDGET, "date_to": DATE_WIDGET}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.fields["object"].subsystem = subsystem
        self.fields["subject"].queryset = subjects_qs(subsystem)
        self.fields["assignee"].queryset = staff_qs(subsystem)
        today = timezone.localdate()
        self.fields["date_from"].initial = self.fields["date_to"].initial = today
        self.order_fields(["scope", "kind", "planned", "basis", "object", "cadastral_number", "address", "subject",
                           "contract_number", "date_from", "date_to", "assignee"])
        style_fields(self)

    def clean_contract_number(self):
        number = self.cleaned_data["contract_number"].strip()
        if not number:
            return None
        contract = LeaseContract.objects.filter(subsystem=self.subsystem, number=number).first()
        if contract is None:
            raise forms.ValidationError("Договор не найден.")
        return contract


class ViolationForm(forms.ModelForm):
    class Meta:
        model = V
        fields = ["kind", "description", "area"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class ControlView(CaseworkView):
    module_code = "P15"

    def events_qs(self):
        return E.objects.filter(subsystem=self.get_subsystem())


class EventListView(ControlView, ListView):
    template_name = "property/control_list.html"
    context_object_name = "events"
    paginate_by = 50
    page_title = "Контроль использования"

    def get_queryset(self):
        qs = self.events_qs().select_related("object", "subject", "assignee")
        p = self.request.GET
        for name, choices in (("status", E.Status), ("scope", E.Scope), ("kind", E.Kind)):
            if p.get(name) in choices.values:
                qs = qs.filter(**{name: p[name]})
        if p.get("year", "").isdigit():
            qs = qs.filter(date_from__year=int(p["year"]))
        if p.get("filter") == "overdue":
            qs = qs.filter(violations__in=svc.overdue_violations(self.get_subsystem()))
        elif p.get("filter") == "planned":
            qs = qs.filter(planned=True)
        elif p.get("filter") == "mine":
            qs = qs.filter(assignee=self.request.user)
        return search(qs, p.get("q"), "number", "erknm_number", "cadastral_number", "address", "subject__name",
                      "object__reg_number").distinct()

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.events_xlsx(self.get_queryset()), "kontrol.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(summary=svc.summary(self.get_subsystem()), filters=self.request.GET, statuses=E.Status.choices,
                   scopes=E.Scope.choices, kinds=E.Kind.choices, query_string=self.query_string(),
                   can_create=self.can("create"), year=timezone.localdate().year)
        return ctx


class EventFormView(ControlView, FormView):
    template_name = "property/casework_form.html"
    form_class = EventForm
    required_action = "create"
    page_title = "Новое контрольное мероприятие"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        return kwargs

    def form_valid(self, form):
        data = dict(form.cleaned_data)
        data["contract"] = data.pop("contract_number")
        try:
            event = svc.create_event(self.get_subsystem(), user=self.request.user, **data)
        except svc.ControlError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Зарегистрировано мероприятие {event.number}.")
        return redirect("property-control-detail", pk=event.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-control")
        return ctx


class EventDetailView(ControlView, TemplateView):
    template_name = "property/control_detail.html"

    def get_event(self):
        return get_object_or_404(self.events_qs().select_related("object", "subject", "contract", "assignee"),
                                 pk=self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        event = self.get_event()
        export = request.GET.get("export")
        if export == "act":
            return docx_response(pt.render(event.subsystem, "control_act", svc.document_context(event)), f"akt_{event.pk}.docx")
        if export == "prescription":
            return docx_response(pt.render(event.subsystem, "control_prescription", svc.prescription_context(event)),
                                 f"predpisanie_{event.pk}.docx")
        if request.GET.get("photo"):
            photo = get_object_or_404(event.photos.select_related("document"), pk=request.GET["photo"])
            return FileResponse(photo.document.file.open("rb"), filename=photo.document.file.name.rsplit("/", 1)[-1])
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        event = self.get_event()
        action = request.POST.get("action")
        self.require("delete" if action in ("cancel", "close") else "change")
        day = parse_date(request.POST.get("day") or "") or timezone.localdate()
        violation = None
        if request.POST.get("violation"):
            violation = get_object_or_404(event.violations, pk=request.POST["violation"])
        user = request.user
        try:
            if action == "start":
                svc.start(event, day=day, user=user)
            elif action == "warning":
                svc.announce_warning(event, day=day, text=request.POST.get("text", "").strip(), user=user)
            elif action == "violation":
                form = ViolationForm(request.POST)
                if not form.is_valid():
                    raise svc.ControlError("Заполните вид и описание нарушения")
                svc.add_violation(event, **form.cleaned_data)
            elif action == "act":
                svc.record_act(event, number=request.POST.get("number", "").strip(), day=day,
                               findings=request.POST.get("findings", "").strip(), user=user)
            elif action == "prescribe":
                deadline = parse_date(request.POST.get("deadline") or "")
                if deadline is None:
                    raise svc.ControlError("Укажите срок устранения")
                svc.prescribe(violation, number=request.POST.get("number", "").strip() or f"{event.number}/{violation.pk}",
                              day=day, deadline=deadline, user=user)
            elif action == "fix":
                svc.fix(violation, day=day, note=request.POST.get("note", ""), user=user)
            elif action == "refer":
                svc.refer(violation, to=request.POST.get("to", "").strip(), day=day, user=user)
            elif action == "photo":
                for upload in request.FILES.getlist("photo")[:20] or [None]:
                    svc.add_photo(event, upload=upload, lat=request.POST.get("lat"), lng=request.POST.get("lng"),
                                  accuracy=request.POST.get("accuracy"), violation=violation,
                                  note=request.POST.get("note", "").strip(), user=user)
            elif action == "close":
                svc.close(event, day=day, user=user)
            elif action == "cancel":
                svc.cancel(event, day=day, reason=request.POST.get("reason", "").strip(), user=user)
            messages.success(request, "Сохранено.")
        except svc.ControlError as exc:
            messages.error(request, str(exc))
        return redirect("property-control-detail", pk=event.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        event = self.get_event()
        ctx.update(
            event=event, page_title=f"Мероприятие {event.number}", events=history(event),
            violations=event.violations.all(), violation_form=ViolationForm(), today=timezone.localdate(),
            photos=event.photos.select_related("violation"),
            can_change=self.can("change"), can_manage=self.can("delete"),
        )
        return ctx

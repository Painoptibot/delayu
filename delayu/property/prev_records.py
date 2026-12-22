"""Ранее учтённые объекты (518-ФЗ): реестр дел, карточка, этапы, документы, сводный отчёт."""

from django import forms
from django.contrib import messages
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property import PropertyPrevRecordCase, PropertySubject
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_prev_records as svc

Case = PropertyPrevRecordCase


class CaseForm(forms.ModelForm):
    class Meta:
        model = Case
        fields = [
            "cadastral_number", "object_kind", "address", "area", "candidate", "right_kind", "right_document",
            "identified_at", "inspection_act_date", "assignee", "notes",
        ]
        widgets = {"identified_at": DATE_WIDGET, "inspection_act_date": DATE_WIDGET, "notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.fields["candidate"].queryset = PropertySubject.objects.filter(subsystem=subsystem, is_active=True)
        from django.contrib.auth import get_user_model

        self.fields["assignee"].queryset = get_user_model().objects.filter(
            subsystem_memberships__subsystem=subsystem
        ).distinct()
        if not self.instance.pk:
            self.fields["identified_at"].initial = timezone.localdate()
        style_fields(self)

    def clean_cadastral_number(self):
        from delayu.services.property_registry import CADASTRAL_RE

        value = self.cleaned_data["cadastral_number"].strip()
        if not CADASTRAL_RE.match(value):
            raise forms.ValidationError("Формат кадастрового номера: 23:43:0000000:123.")
        open_cases = Case.objects.filter(subsystem=self.subsystem, cadastral_number=value).exclude(stage=Case.Stage.CLOSED)
        if self.instance.pk:
            open_cases = open_cases.exclude(pk=self.instance.pk)
        if open_cases.exists():
            raise forms.ValidationError(f"По объекту уже ведётся дело {open_cases.first().number}.")
        return value


class AdvanceForm(forms.Form):
    day = forms.DateField(label="Дата", widget=DATE_WIDGET)
    decision_number = forms.CharField(label="Номер решения", max_length=64, required=False)
    note = forms.CharField(label="Комментарий", max_length=512, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["day"].initial = timezone.localdate()
        style_fields(self)


class CloseForm(forms.Form):
    result = forms.ChoiceField(
        label="Результат",
        choices=[(c, label) for c, label in Case.Result.choices if c in (Case.Result.CEASED, Case.Result.OBJECTION, Case.Result.NOT_FOUND)],
    )
    day = forms.DateField(label="Дата", widget=DATE_WIDGET)
    note = forms.CharField(label="Комментарий", max_length=512, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["day"].initial = timezone.localdate()
        style_fields(self)


class PrevView(PropertyView):
    module_code = "P01"

    def cases_qs(self):
        return Case.objects.filter(subsystem=self.get_subsystem())


class PrevListView(PrevView, ListView):
    template_name = "property/prev_list.html"
    context_object_name = "cases"
    paginate_by = 50
    page_title = "Ранее учтённые объекты (518-ФЗ)"

    def get_queryset(self):
        qs = self.cases_qs().select_related("candidate", "assignee")
        params = self.request.GET
        if params.get("stage") in Case.Stage.values:
            qs = qs.filter(stage=params["stage"])
        if params.get("filter") == "ready":
            qs = qs.filter(stage=Case.Stage.DRAFT, objection_deadline__lt=timezone.localdate())
        elif params.get("filter") == "mine":
            qs = qs.filter(assignee=self.request.user)
        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(cadastral_number__icontains=q) | Q(address__icontains=q))
        return qs

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            response = HttpResponse(
                svc.cases_xlsx(self.get_queryset()),
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            response["Content-Disposition"] = 'attachment; filename="dela_518_fz.xlsx"'
            return response
        if request.GET.get("export") == "summary":
            response = HttpResponse(
                svc.summary_docx(self.get_subsystem()),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
            response["Content-Disposition"] = 'attachment; filename="svodnyj_otchet_518_fz.docx"'
            return response
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            summary=svc.summary(self.get_subsystem()),
            filters=self.request.GET,
            stages=Case.Stage.choices,
            query_string=query.urlencode(),
            can_create=self.can("create"),
        )
        return ctx


class PrevFormView(PrevView, FormView):
    template_name = "property/prev_form.html"
    form_class = CaseForm

    def dispatch(self, request, *args, **kwargs):
        self.required_action = "change" if "pk" in kwargs else "create"
        return super().dispatch(request, *args, **kwargs)

    def get_case(self):
        if not hasattr(self, "case"):
            pk = self.kwargs.get("pk")
            self.case = get_object_or_404(self.cases_qs(), pk=pk) if pk else None
        return self.case

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        if self.get_case():
            kwargs["instance"] = self.get_case()
        return kwargs

    def form_valid(self, form):
        if self.get_case():
            case = form.save()
            messages.success(self.request, "Сведения по делу сохранены.")
        else:
            data = {k: v for k, v in form.cleaned_data.items()}
            case = svc.open_case(self.get_subsystem(), user=self.request.user, **data)
            messages.success(self.request, f"Открыто дело {case.number}.")
        return redirect("property-prev-detail", pk=case.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        case = self.get_case()
        ctx.update(case=case, page_title=f"Дело {case.number}" if case else "Новое дело (518-ФЗ)")
        return ctx


class PrevDetailView(PrevView, TemplateView):
    template_name = "property/prev_detail.html"

    def get_case(self):
        return get_object_or_404(self.cases_qs().select_related("candidate", "assignee"), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        if not self.can("change"):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        case = self.get_case()
        action = request.POST.get("action")
        try:
            if action == "advance":
                form = AdvanceForm(request.POST)
                if not form.is_valid():
                    raise svc.PrevRecordError("Укажите дату")
                svc.advance(case, day=form.cleaned_data["day"], user=request.user, note=form.cleaned_data["note"],
                            decision_number=form.cleaned_data["decision_number"])
                messages.success(request, f"Этап: {case.get_stage_display()}.")
            elif action == "close":
                form = CloseForm(request.POST)
                if not form.is_valid():
                    raise svc.PrevRecordError("Укажите результат и дату")
                svc.close_case(case, result=form.cleaned_data["result"], day=form.cleaned_data["day"],
                               user=request.user, note=form.cleaned_data["note"])
                messages.success(request, "Дело закрыто.")
            elif action == "document":
                document = svc.generate_document(case, request.POST.get("code", ""), request.user)
                return FileResponse(document.file.open("rb"), as_attachment=True,
                                    filename=document.file.name.rsplit("/", 1)[-1])
        except svc.PrevRecordError as exc:
            messages.error(request, str(exc))
        return redirect("property-prev-detail", pk=case.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        case = self.get_case()
        target = svc.next_stage(case)
        ctx.update(
            case=case,
            page_title=f"Дело {case.number}",
            events=case.events.select_related("author", "document"),
            next_stage=target,
            next_stage_label=Case.Stage(target).label if target else "",
            needs_decision_number=target == Case.Stage.DECISION,
            stage_order=[(s, Case.Stage(s).label, svc.STAGE_ORDER.index(s) <= svc.STAGE_ORDER.index(case.stage)) for s in svc.STAGE_ORDER],
            documents=[(code, spec["label"]) for code, spec in svc.DOCUMENTS.items() if case.stage in spec["stages"]],
            advance_form=AdvanceForm(),
            close_form=CloseForm(),
            can_change=self.can("change") and case.stage != Case.Stage.CLOSED,
            objection_over=svc.objection_period_over(case),
        )
        return ctx

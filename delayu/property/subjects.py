"""P02 «Субъекты и права»: реестр субъектов, карточка, проверка дублей по ИНН/ОГРН."""

from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property import PropertyObject, PropertySubject
from delayu.property.forms import SubjectForm
from delayu.property.registry import PropertyView
from delayu.services.access import user_can
from delayu.services.property_objects import save_subject, subject_history_rows


class SubjectView(PropertyView):
    module_code = "P02"

    def subjects_qs(self):
        return PropertySubject.objects.filter(subsystem=self.get_subsystem())


class SubjectListView(SubjectView, ListView):
    template_name = "property/subjects_list.html"
    context_object_name = "subjects"
    paginate_by = 50
    page_title = "Субъекты"

    def get_queryset(self):
        qs = self.subjects_qs().annotate(
            objects_count=Count("held_objects", filter=Q(held_objects__status=PropertyObject.Status.ACTIVE))
        )
        params = self.request.GET
        if params.get("kind") in PropertySubject.Kind.values:
            qs = qs.filter(kind=params["kind"])
        if params.get("holders") == "1":
            qs = qs.filter(is_balance_holder=True)
        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(short_name__icontains=q) | Q(inn=q) | Q(ogrn=q))
        return qs.order_by("name")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            filters=self.request.GET,
            kinds=PropertySubject.Kind.choices,
            query_string=query.urlencode(),
            can_create=self.can("create"),
            pii_hidden=not self.can("change"),
        )
        return ctx


class SubjectFormView(SubjectView, FormView):
    template_name = "property/subject_form.html"
    form_class = SubjectForm

    def dispatch(self, request, *args, **kwargs):
        self.required_action = "change" if "pk" in kwargs else "create"
        return super().dispatch(request, *args, **kwargs)

    def get_subject(self):
        if not hasattr(self, "subject"):
            pk = self.kwargs.get("pk")
            self.subject = get_object_or_404(self.subjects_qs(), pk=pk) if pk else None
        return self.subject

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        if self.get_subject():
            kwargs["instance"] = self.get_subject()
        return kwargs

    def form_valid(self, form):
        subject = form.save(commit=False)
        subject.subsystem = self.get_subsystem()
        save_subject(
            subject,
            effective=form.cleaned_data.get("effective_date"),
            author=self.request.user,
            note=form.cleaned_data.get("change_note", ""),
        )
        messages.success(self.request, "Сведения о субъекте сохранены.")
        return redirect("property-subject-detail", pk=subject.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subject = self.get_subject()
        ctx.update(
            subject=subject,
            page_title=f"Субъект: {subject}" if subject else "Новый субъект",
            duplicates=getattr(ctx.get("form"), "duplicates", []),
        )
        return ctx


class SubjectDetailView(SubjectView, TemplateView):
    template_name = "property/subject_detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subject = get_object_or_404(self.subjects_qs(), pk=kwargs["pk"])
        ctx.update(
            subject=subject,
            page_title=str(subject),
            held_objects=subject.held_objects.filter(status=PropertyObject.Status.ACTIVE).order_by("reg_number")[:200],
            rights=subject.rights.select_related("object").order_by("-date_from")[:200],
            encumbrances=subject.encumbrances.select_related("object").order_by("-date_from")[:200],
            history_rows=subject_history_rows(subject),
            can_change=self.can("change"),
            pii_hidden=subject.kind == PropertySubject.Kind.PERSON and not self.can("change"),
            can_egrul=user_can(self.request.user, "P10", "create") and subject.kind != PropertySubject.Kind.PERSON
            and bool(subject.inn),
            can_persons=user_can(self.request.user, "P10", "create"),
            egrul_exchanges=subject.exchanges.order_by("-created_at")[:5]
            if user_can(self.request.user, "P10", "view") else [],
        )
        return ctx

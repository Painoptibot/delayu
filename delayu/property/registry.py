"""P01 «Реестр имущества»: рубрикатор, список, карточка, включение, изменение, исключение, выписки."""

from __future__ import annotations

import io

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.mixins import ModulePermissionMixin
from delayu.models import DocumentFile, GarObject
from delayu.models_property import (
    PropertyAttachment,
    PropertyEncumbrance,
    PropertyExtract,
    PropertyLegalState,
    PropertyObject,
    PropertyRight,
)
from delayu.property import forms as pforms
from delayu.property.base import PropertySubsystemMixin
from delayu.services import property_card, property_geo
from delayu.services import property_history as history
from delayu.services.access import user_can
from delayu.services.property_extract import ExtractError, issue_extract
from delayu.services.property_gar import ADDRESSED_KINDS
from delayu.services.property_objects import (
    basis_from_data,
    change_object,
    encumbrances_on,
    exclude_object,
    include_object,
    legal_states_on,
    rights_on,
)
from delayu.services.property_registry import (
    SECTIONS,
    SUBSECTIONS,
    attr_display,
    kind_attrs,
    subsection_for,
)

K = PropertyObject.Kind


class PropertyView(PropertySubsystemMixin, ModulePermissionMixin):
    module_code = "P01"

    def can(self, action: str) -> bool:
        return user_can(self.request.user, self.module_code, action)

    def objects_qs(self):
        return PropertyObject.objects.filter(subsystem=self.get_subsystem())

    def get_object_or_404(self, pk):
        return get_object_or_404(self.objects_qs(), pk=pk)


def registry_queryset(qs, params):
    subsection = params.get("subsection", "")
    if subsection in SUBSECTIONS:
        qs = qs.filter(subsection=subsection)
    elif subsection in SECTIONS:
        qs = qs.filter(subsection__startswith=f"{subsection}.")
    kind = params.get("kind", "")
    if kind in K.values:
        qs = qs.filter(kind=kind)
    status = params.get("status", "active")
    if status in PropertyObject.Status.values:
        qs = qs.filter(status=status)
    treasury = params.get("treasury", "")
    if treasury == "1":
        qs = qs.filter(in_treasury=True)
    elif treasury == "0":
        qs = qs.filter(in_treasury=False)
    holder = params.get("holder", "")
    if holder.isdigit():
        qs = qs.filter(holder_id=int(holder))
    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(reg_number__icontains=q)
            | Q(name__icontains=q)
            | Q(address__icontains=q)
            | Q(cadastral_number__icontains=q)
            | Q(legacy_id=q)
        )
    return qs


class RegistryListView(PropertyView, ListView):
    template_name = "property/registry_list.html"
    context_object_name = "objects"
    paginate_by = 50
    page_title = "Реестр имущества"

    def get_queryset(self):
        return registry_queryset(self.objects_qs(), self.request.GET).select_related("holder").order_by("reg_number")

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return self.export_xlsx()
        return super().get(request, *args, **kwargs)

    def export_xlsx(self):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Реестр"
        ws.append([
            "Реестровый номер", "Подраздел", "Вид", "Наименование", "Адрес", "Кадастровый номер",
            "Площадь, кв. м", "Правообладатель", "В казне", "Статус", "Дата включения", "Дата исключения",
        ])
        for obj in self.get_queryset().iterator(chunk_size=2000):
            ws.append([
                obj.reg_number, obj.subsection, obj.get_kind_display(), obj.name, obj.address,
                obj.cadastral_number, float(obj.area) if obj.area is not None else None,
                str(obj.holder) if obj.holder else "", "да" if obj.in_treasury else "",
                obj.get_status_display(), obj.included_at, obj.excluded_at,
            ])
        buf = io.BytesIO()
        wb.save(buf)
        response = HttpResponse(
            buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = f'attachment; filename="reestr_{timezone.localdate():%Y%m%d}.xlsx"'
        return response

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        params = self.request.GET
        status = params.get("status", "active")
        base = self.objects_qs()
        if status in PropertyObject.Status.values:
            base = base.filter(status=status)
        counts = dict(base.values_list("subsection").annotate(n=Count("pk")).values_list("subsection", "n"))
        rubricator = []
        for section, title in SECTIONS.items():
            subs = [
                {"code": code, "title": name, "count": counts.get(code, 0)}
                for code, name in SUBSECTIONS.items() if code.startswith(f"{section}.")
            ]
            rubricator.append({"code": section, "title": title, "count": sum(s["count"] for s in subs), "subs": subs})
        query = params.copy()
        query.pop("page", None)
        ctx.update(
            rubricator=rubricator,
            total=sum(counts.values()),
            filters=params,
            current_subsection=params.get("subsection", ""),
            current_status=status,
            kinds=K.choices,
            statuses=PropertyObject.Status.choices,
            query_string=query.urlencode(),
            can_create=self.can("create"),
            can_egrn=user_can(self.request.user, "P10", "create"),
        )
        return ctx


class ObjectKindPickView(PropertyView, TemplateView):
    template_name = "property/object_kind_pick.html"
    required_action = "create"
    page_title = "Включение объекта в реестр"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        groups = []
        for code, title in SUBSECTIONS.items():
            kinds = [(k, label) for k, label in K.choices if subsection_for(k) == code]
            groups.append({"code": code, "title": title, "kinds": kinds})
        ctx["groups"] = groups
        return ctx


class ObjectFormView(PropertyView, FormView):
    template_name = "property/object_form.html"
    form_class = pforms.PropertyObjectForm

    def dispatch(self, request, *args, **kwargs):
        self.required_action = "change" if "pk" in kwargs else "create"
        return super().dispatch(request, *args, **kwargs)

    def setup_object(self):
        if not hasattr(self, "obj"):
            pk = self.kwargs.get("pk")
            if pk:
                self.obj = self.get_object_or_404(pk)
                if self.obj.status == PropertyObject.Status.EXCLUDED:
                    raise PermissionDenied("Объект исключён из реестра")
                self.kind = self.obj.kind
            else:
                self.obj = None
                self.kind = self.request.GET.get("kind") or self.request.POST.get("kind")
                if self.kind not in K.values:
                    raise Http404("Не выбран вид объекта")

    def get_form_kwargs(self):
        self.setup_object()
        kwargs = super().get_form_kwargs()
        kwargs.update(subsystem=self.get_subsystem(), kind=self.kind)
        if self.obj:
            kwargs["instance"] = self.obj
        return kwargs

    def form_valid(self, form):
        subsystem = self.get_subsystem()
        data = form.cleaned_data
        with transaction.atomic():
            basis = basis_from_data(subsystem, data)
            if self.obj is None:
                obj = include_object(
                    subsystem,
                    kind=self.kind,
                    fields=form.field_values(),
                    attrs=form.attr_values(),
                    included_at=data["included_at"],
                    basis=basis,
                    author=self.request.user,
                )
                messages.success(self.request, f"Объект включён в реестр под номером {obj.reg_number}.")
            else:
                obj = self.obj
                try:
                    version = change_object(
                        obj,
                        fields=form.field_values(),
                        attrs=form.attr_values(),
                        effective=data["effective_date"],
                        basis=basis,
                        author=self.request.user,
                        note=data.get("note", ""),
                    )
                except history.HistoryError as exc:
                    form.add_error("effective_date", str(exc))
                    transaction.set_rollback(True)
                    return self.form_invalid(form)
                if version is None:
                    transaction.set_rollback(True)
                    messages.info(self.request, "Изменений нет.")
                else:
                    messages.success(self.request, f"Изменения сохранены, действуют с {data['effective_date']:%d.%m.%Y}.")
        return redirect("property-object-detail", pk=obj.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            obj=self.obj,
            kind=self.kind,
            kind_label=K(self.kind).label,
            subsection=subsection_for(self.kind),
            page_title=(f"Изменение объекта {self.obj.reg_number}" if self.obj else f"Новый объект: {K(self.kind).label}"),
        )
        return ctx


TABS = (
    ("main", "Основное"),
    ("rights", "Права и обременения"),
    ("values", "Стоимость"),
    ("links", "Связи"),
    ("contracts", "Договоры"),
    ("files", "Документы и сканы"),
    ("history", "История"),
    ("extracts", "Выписки"),
)


class ObjectDetailView(PropertyView, TemplateView):
    template_name = "property/object_detail.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        obj = self.get_object_or_404(kwargs["pk"])
        today = timezone.localdate()
        on = parse_date(self.request.GET.get("on") or "") or today
        tab = self.request.GET.get("tab", "main")
        state = history.state_on(obj, on)
        main_rows = []
        if state is not None:
            for key in history.TRACKED_FIELDS:
                if key in ("cadastral_number", "area", "length_m", "oktmo") and not obj.subsection.startswith("1."):
                    continue
                main_rows.append((history.field_label(obj, key), history.display_value(obj, key, state.get(key))))
        attr_rows = []
        if state is not None:
            for attr in kind_attrs(obj.kind):
                value = state.get(history.ATTR_PREFIX + attr.code)
                attr_rows.append((attr.label, attr_display(obj.kind, attr.code, value) or "—"))
        from delayu.services.property_contracts import contracts_for_object

        ctx.update(
            obj=obj,
            page_title=f"{obj.reg_number} — {obj.name}",
            contracts=contracts_for_object(obj).select_related("tenant") if tab == "contracts" else [],
            can_contract=user_can(self.request.user, "P03", "create"),
            on=on,
            is_today=on == today,
            tab=tab if tab in dict(TABS) else "main",
            tabs=TABS,
            state=state,
            main_rows=main_rows,
            attr_rows=attr_rows,
            subsection_title=SUBSECTIONS[obj.subsection],
            rights_now=rights_on(obj, on),
            encumbrances_now=encumbrances_on(obj, on),
            legal_states_now=legal_states_on(obj, on),
            rights=obj.rights.select_related("holder", "basis", "termination_basis"),
            encumbrances=obj.encumbrances.select_related("beneficiary", "basis"),
            legal_states=obj.legal_states.select_related("basis"),
            values=obj.values.order_by("kind", "-date"),
            links_out=obj.links_out.select_related("to_object"),
            links_in=obj.links_in.select_related("from_object"),
            children=obj.children.all(),
            attachments=obj.attachments.select_related("document"),
            history_rows=history.history_rows(obj) if tab == "history" else [],
            extracts=obj.extracts.order_by("-issued_at")[:50],
            disposal=getattr(obj, "disposal", None),
            can_change=self.can("change") and obj.status == PropertyObject.Status.ACTIVE,
            can_delete=self.can("delete") and obj.status == PropertyObject.Status.ACTIVE,
            can_extract=self.can("create"),
            extract_form=pforms.ExtractForm(initial={"on_date": on}),
            can_documents=user_can(self.request.user, "P07", "view"),
            can_documents_create=user_can(self.request.user, "P07", "create"),
            can_egrn=user_can(self.request.user, "P10", "create") and bool(obj.cadastral_number),
            egrn_exchanges=obj.exchanges.order_by("-created_at")[:5] if user_can(self.request.user, "P10", "view") else [],
            gar_address=GarObject.objects.filter(guid=obj.gar_guid).first() if obj.gar_guid else None,
            gar_applicable=bool(obj.gar_guid) or obj.kind in ADDRESSED_KINDS,
            card_badges=property_card.badges(obj, self.request.user, today),
            card_timeline=property_card.timeline(obj, self.request.user) if tab == "main" else [],
            map_point=getattr(obj, "point", None) if obj.subsection.startswith("1.") else None,
            geo_check=property_geo.check_object(obj) if tab == "main" and obj.subsection.startswith("1.") else None,
            geo_applicable=obj.subsection.startswith("1.") and obj.kind in property_geo.GEO_KINDS,
        )
        if tab == "files" and ctx["can_documents"]:
            from delayu.property.documents import object_documents

            ctx["linked_documents"] = object_documents(obj)
        return ctx


class ObjectExcludeView(PropertyView, FormView):
    template_name = "property/object_exclude.html"
    form_class = pforms.DisposalForm
    required_action = "delete"

    def get_obj(self):
        if not hasattr(self, "obj"):
            self.obj = self.get_object_or_404(self.kwargs["pk"])
        return self.obj

    def form_valid(self, form):
        obj = self.get_obj()
        data = form.cleaned_data
        with transaction.atomic():
            basis = basis_from_data(self.get_subsystem(), data)
            try:
                exclude_object(obj, kind=data["kind"], day=data["date"], basis=basis, author=self.request.user, note=data["note"])
            except history.HistoryError as exc:
                transaction.set_rollback(True)
                form.add_error(None, str(exc))
                return self.form_invalid(form)
        messages.success(self.request, f"Объект {obj.reg_number} исключён из реестра.")
        return redirect("property-object-detail", pk=obj.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["obj"] = self.get_obj()
        ctx["page_title"] = f"Исключение из реестра: {self.get_obj().reg_number}"
        return ctx


RELATED_FORMS = {
    "right": (pforms.RightForm, "Право", "rights"),
    "encumbrance": (pforms.EncumbranceForm, "Ограничение (обременение)", "rights"),
    "legal-state": (pforms.LegalStateForm, "Правовое состояние", "rights"),
    "value": (pforms.ValueForm, "Стоимость", "values"),
    "link": (pforms.LinkForm, "Связь с объектом", "links"),
    "attachment": (pforms.AttachmentForm, "Файл", "files"),
}


class ObjectRelatedAddView(PropertyView, FormView):
    template_name = "property/related_form.html"
    required_action = "change"

    def get_spec(self):
        spec = RELATED_FORMS.get(self.kwargs["kind"])
        if spec is None:
            raise Http404
        return spec

    def get_obj(self):
        if not hasattr(self, "obj"):
            self.obj = self.get_object_or_404(self.kwargs["pk"])
            if self.obj.status != PropertyObject.Status.ACTIVE:
                raise PermissionDenied("Объект исключён из реестра")
        return self.obj

    def get_form_class(self):
        return self.get_spec()[0]

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update(subsystem=self.get_subsystem(), obj=self.get_obj())
        return kwargs

    def form_valid(self, form):
        obj = self.get_obj()
        subsystem = self.get_subsystem()
        kind = self.kwargs["kind"]
        with transaction.atomic():
            if kind == "attachment":
                upload = form.cleaned_data["file"]
                document = DocumentFile.objects.create(
                    subsystem=subsystem,
                    title=form.cleaned_data["title"] or upload.name,
                    doc_type=DocumentFile.DocType.SCAN,
                    file=upload,
                    uploaded_by=self.request.user,
                )
                PropertyAttachment.objects.create(object=obj, kind=form.cleaned_data["kind"], document=document)
            else:
                item = form.save(commit=False)
                if kind == "link":
                    item.from_object = obj
                else:
                    item.object = obj
                    item.basis = basis_from_data(subsystem, form.cleaned_data)
                item.save()
        messages.success(self.request, f"{self.get_spec()[1]}: сведения добавлены.")
        return redirect(f"{reverse('property-object-detail', args=[obj.pk])}?tab={self.get_spec()[2]}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            obj=self.get_obj(),
            title=self.get_spec()[1],
            back_tab=self.get_spec()[2],
            page_title=f"{self.get_spec()[1]}: {self.get_obj().reg_number}",
            multipart=self.kwargs["kind"] == "attachment",
        )
        return ctx


TERMINATE_MODELS = {"right": PropertyRight, "encumbrance": PropertyEncumbrance, "legal-state": PropertyLegalState}


class ObjectRelatedTerminateView(PropertyView, FormView):
    template_name = "property/related_form.html"
    form_class = pforms.TerminateForm
    required_action = "change"

    def get_item(self):
        if not hasattr(self, "item"):
            model = TERMINATE_MODELS.get(self.kwargs["kind"])
            if model is None:
                raise Http404
            self.item = get_object_or_404(
                model, pk=self.kwargs["item_pk"], object__subsystem=self.get_subsystem(), date_to__isnull=True
            )
        return self.item

    def form_valid(self, form):
        item = self.get_item()
        data = form.cleaned_data
        if data["date_to"] <= item.date_from:
            form.add_error("date_to", "Дата прекращения должна быть позже даты начала.")
            return self.form_invalid(form)
        with transaction.atomic():
            item.date_to = data["date_to"]
            item.termination_basis = basis_from_data(self.get_subsystem(), data)
            item.save(update_fields=["date_to", "termination_basis"])
        messages.success(self.request, "Сведения прекращены.")
        return redirect(f"{reverse('property-object-detail', args=[item.object_id])}?tab=rights")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        item = self.get_item()
        ctx.update(
            obj=item.object, title=f"Прекращение: {item.get_kind_display()}", back_tab="rights",
            page_title=f"Прекращение: {item.get_kind_display()}", multipart=False,
        )
        return ctx


class ExtractIssueView(PropertyView, FormView):
    """Выписка по одному объекту (pk) или группе (ids=1,2,3)."""

    form_class = pforms.ExtractForm
    http_method_names = ["post"]
    required_action = "create"

    def form_valid(self, form):
        ids = self.request.POST.getlist("ids") or [self.kwargs.get("pk")]
        objects = list(self.objects_qs().filter(pk__in=[i for i in ids if i]).order_by("reg_number"))
        try:
            extract = issue_extract(
                self.get_subsystem(),
                objects,
                day=form.cleaned_data["on_date"],
                user=self.request.user,
                recipient=form.cleaned_data["recipient"],
                purpose=form.cleaned_data["purpose"],
            )
        except ExtractError as exc:
            messages.error(self.request, str(exc))
            return redirect(self.request.META.get("HTTP_REFERER") or reverse("property-registry"))
        messages.success(self.request, f"Сформирована выписка № {extract.number}.")
        return redirect("property-extract-download", pk=extract.pk)

    def form_invalid(self, form):
        messages.error(self.request, "Укажите дату, на которую нужны сведения.")
        return redirect(self.request.META.get("HTTP_REFERER") or reverse("property-registry"))


class ExtractListView(PropertyView, ListView):
    template_name = "property/extracts_list.html"
    context_object_name = "extracts"
    paginate_by = 50
    page_title = "Журнал выписок из реестра"

    def get_queryset(self):
        return (
            PropertyExtract.objects.filter(subsystem=self.get_subsystem())
            .select_related("author")
            .prefetch_related("items")
        )


class ExtractDownloadView(PropertyView, TemplateView):
    def get(self, request, *args, **kwargs):
        extract = get_object_or_404(PropertyExtract, pk=kwargs["pk"], subsystem=self.get_subsystem())
        if not extract.document_id:
            raise Http404
        return FileResponse(
            extract.document.file.open("rb"), as_attachment=True, filename=f"vypiska_{extract.number}.docx"
        )


class AttachmentDownloadView(PropertyView, TemplateView):
    def get(self, request, *args, **kwargs):
        attachment = get_object_or_404(
            PropertyAttachment, pk=kwargs["pk"], object__subsystem=self.get_subsystem()
        )
        document = attachment.document
        return FileResponse(document.file.open("rb"), as_attachment=True, filename=document.file.name.rsplit("/", 1)[-1])

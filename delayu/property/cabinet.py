"""Кабинет балансодержателя (P08): свои объекты, выписки, заявки, рассмотрение в департаменте."""

from __future__ import annotations

import io
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models import (
    DocumentFile,
    HolderRequest,
    PropertyBasisDocument,
    PropertyDisposal,
    PropertyExtract,
    PropertyObject,
    PropertyRight,
    PropertyValue,
)
from delayu.property.forms import DATE_WIDGET, PropertyObjectForm, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_history as history
from delayu.services import property_holder as ph
from delayu.services.access import user_can
from delayu.services.property_extract import ExtractError, issue_extract
from delayu.services.property_objects import encumbrances_on, legal_states_on, rights_on
from delayu.services.property_registry import (
    SUBSECTIONS,
    attr_display,
    kind_attrs,
    subsection_for,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_XLSX = 10 * 1024 * 1024
R = HolderRequest


class CabinetView(PropertyView):
    module_code = "P08"

    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied

    @property
    def is_reviewer(self) -> bool:
        return self.can("delete")

    def subjects(self):
        if not hasattr(self, "_subjects"):
            self._subjects = ph.holder_subjects(self.get_membership())
        return self._subjects

    def objects_qs(self):
        if self.is_reviewer:
            return PropertyObject.objects.filter(subsystem=self.get_subsystem())
        return ph.own_objects(self.get_subsystem(), self.subjects())

    def requests_qs(self):
        qs = R.objects.filter(subsystem=self.get_subsystem())
        if not self.is_reviewer:
            qs = qs.filter(holder__in=self.subjects())
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(is_reviewer=self.is_reviewer, holders=list(self.subjects()))
        return ctx


# --- свои объекты -------------------------------------------------------------

class CabinetHomeView(CabinetView, ListView):
    template_name = "property/cabinet.html"
    context_object_name = "objects"
    paginate_by = 50
    page_title = "Кабинет балансодержателя"

    def get(self, request, *args, **kwargs):
        if self.is_reviewer and not self.subjects().exists():
            return redirect(f"{reverse('property-holder-requests')}?status=submitted")
        if request.GET.get("export") == "xlsx":
            return self.export_xlsx()
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        g = self.request.GET
        qs = self.objects_qs().select_related("holder")
        status = g.get("status", "active")
        if status in PropertyObject.Status.values:
            qs = qs.filter(status=status)
        if g.get("kind") in PropertyObject.Kind.values:
            qs = qs.filter(kind=g["kind"])
        q = (g.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(reg_number__icontains=q) | Q(name__icontains=q) | Q(address__icontains=q)
                           | Q(cadastral_number__icontains=q))
        return qs.order_by("reg_number")

    def export_xlsx(self):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Объекты"
        ws.append(["Реестровый номер", "Вид", "Наименование", "Адрес", "Кадастровый номер", "Площадь, кв. м",
                   "Балансовая стоимость, руб.", "Остаточная стоимость, руб.", "На дату", "Статус"])
        for obj in self.get_queryset():
            values = ph.latest_values(obj)
            balance, residual = values.get(PropertyValue.Kind.BALANCE), values.get(PropertyValue.Kind.RESIDUAL)
            ws.append([obj.reg_number, obj.get_kind_display(), obj.name, obj.address, obj.cadastral_number,
                       float(obj.area) if obj.area is not None else None,
                       float(balance.amount) if balance else None, float(residual.amount) if residual else None,
                       balance.date if balance else None, obj.get_status_display()])
        buf = io.BytesIO()
        wb.save(buf)
        response = HttpResponse(buf.getvalue(), content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="moi_obekty_{timezone.localdate():%Y%m%d}.xlsx"'
        return response

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        page = list(ctx["objects"])
        balances = {}
        for value in PropertyValue.objects.filter(object__in=page, kind=PropertyValue.Kind.BALANCE).order_by("object", "-date", "-pk"):
            balances.setdefault(value.object_id, value)
        for obj in page:
            obj.balance = balances.get(obj.pk)
        own = self.objects_qs()
        req_counts = dict(self.requests_qs().order_by().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            objects=page,
            filters=self.request.GET,
            kinds=PropertyObject.Kind.choices,
            totals={
                "active": own.filter(status=PropertyObject.Status.ACTIVE).count(),
                "excluded": own.filter(status=PropertyObject.Status.EXCLUDED).count(),
                "submitted": req_counts.get(R.Status.SUBMITTED, 0),
                "accepted": req_counts.get(R.Status.ACCEPTED, 0),
                "rejected": req_counts.get(R.Status.REJECTED, 0),
            },
            recent=self.requests_qs().select_related("object")[:5],
            query_string=query.urlencode(),
            can_request=self.can("create") and bool(ctx["holders"]),
            today=timezone.localdate(),
        )
        return ctx


class CabinetObjectView(CabinetView, TemplateView):
    template_name = "property/cabinet_object.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        obj = self.get_object_or_404(kwargs["pk"])
        today = timezone.localdate()
        state = history.state_on(obj, today) or history.state_on(obj, obj.excluded_at or today) or {}
        main_rows = []
        for key in history.TRACKED_FIELDS:
            if key in ("cadastral_number", "area", "length_m", "oktmo") and not obj.subsection.startswith("1."):
                continue
            if key in ("parent_id",):
                continue
            main_rows.append((history.field_label(obj, key), history.display_value(obj, key, state.get(key))))
        attr_rows = [(a.label, attr_display(obj.kind, a.code, state.get(history.ATTR_PREFIX + a.code)) or "—")
                     for a in kind_attrs(obj.kind)]
        active = obj.status == PropertyObject.Status.ACTIVE
        ctx.update(
            obj=obj,
            page_title=f"{obj.reg_number} — {obj.name}",
            subsection_title=SUBSECTIONS[obj.subsection],
            main_rows=main_rows,
            attr_rows=attr_rows,
            rights_now=rights_on(obj, today),
            encumbrances_now=encumbrances_on(obj, today),
            legal_states_now=legal_states_on(obj, today),
            values=obj.values.order_by("kind", "-date", "-pk"),
            history_rows=history.history_rows(obj),
            disposal=getattr(obj, "disposal", None),
            requests=obj.holder_requests.select_related("author")[:20],
            open_request=obj.holder_requests.filter(status=R.Status.SUBMITTED, kind__in=(R.Kind.CHANGE, R.Kind.DISPOSAL)).first(),
            can_request=active and self.can("create") and bool(ctx["holders"]),
            can_registry=user_can(self.request.user, "P01", "view"),
            today=today,
        )
        return ctx


class CabinetExtractView(CabinetView, TemplateView):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        ids = [i for i in request.POST.getlist("ids") if i.isdigit()]
        day = parse_date(request.POST.get("on_date") or "") or timezone.localdate()
        objects = list(self.objects_qs().filter(pk__in=ids).order_by("reg_number"))
        if not objects:
            messages.error(request, "Отметьте объекты для выписки.")
            return redirect("property-cabinet")
        holder_names = ", ".join(str(s) for s in self.subjects()) or str(objects[0].holder or "")
        try:
            extract = issue_extract(self.get_subsystem(), objects, day=day, user=request.user, recipient=holder_names,
                                    purpose="Сверка сведений реестра балансодержателем")
        except ExtractError as exc:
            messages.error(request, str(exc))
            return redirect("property-cabinet")
        messages.success(request, f"Сформирована выписка № {extract.number}.")
        return redirect("property-cabinet-extract-download", pk=extract.pk)


class CabinetExtractDownloadView(CabinetView, TemplateView):
    def get(self, request, *args, **kwargs):
        extract = get_object_or_404(PropertyExtract, pk=kwargs["pk"], subsystem=self.get_subsystem())
        item_ids = set(extract.items.values_list("pk", flat=True))
        if not item_ids or item_ids - set(self.objects_qs().filter(pk__in=item_ids).values_list("pk", flat=True)):
            raise Http404
        if not extract.document_id:
            raise Http404
        return FileResponse(extract.document.file.open("rb"), as_attachment=True, filename=f"vypiska_{extract.number}.docx")


# --- заявки -------------------------------------------------------------------

class RequestListView(CabinetView, ListView):
    template_name = "property/holder_requests.html"
    context_object_name = "requests"
    paginate_by = 50
    page_title = "Заявки балансодержателей"

    def get_queryset(self):
        g = self.request.GET
        qs = self.requests_qs().select_related("holder", "object", "author", "reviewer")
        if g.get("status") in R.Status.values:
            qs = qs.filter(status=g["status"])
        if g.get("kind") in R.Kind.values:
            qs = qs.filter(kind=g["kind"])
        q = (g.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(object__reg_number__icontains=q) | Q(holder__name__icontains=q)
                           | Q(holder__inn=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        counts = dict(self.requests_qs().order_by().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            filters=self.request.GET,
            statuses=R.Status.choices,
            kinds=R.Kind.choices,
            counts=[(v, label, counts.get(v, 0)) for v, label in R.Status.choices],
            query_string=query.urlencode(),
            can_request=self.can("create") and bool(ctx["holders"]),
        )
        return ctx


def _setup_basis(form, *, comment_label="Пояснение к заявке"):
    for name in ("basis_issuer", "note"):
        form.fields.pop(name, None)
    form.fields["basis_kind"].choices = [(k.value, k.label) for k in ph.BASIS_KINDS]
    form.fields["basis_kind"].initial = PropertyBasisDocument.Kind.ORDER
    form.fields["basis_number"].required = True
    form.fields["basis_date"].required = True
    form.fields["basis_title"].label = "Наименование документа"
    form.fields["comment"] = forms.CharField(label=comment_label, required=False, widget=forms.Textarea(attrs={"rows": 3}))
    style_fields(form)


class BasisForm(forms.Form):
    basis_kind = forms.ChoiceField(label="Вид документа-основания")
    basis_number = forms.CharField(label="Номер", max_length=128)
    basis_date = forms.DateField(label="Дата", widget=DATE_WIDGET)
    basis_title = forms.CharField(label="Наименование документа", max_length=512, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _setup_basis(self)

    def basis(self) -> dict:
        d = self.cleaned_data
        return {"kind": d["basis_kind"], "number": d["basis_number"], "date": d["basis_date"], "title": d.get("basis_title", "")}


def _basis_of(form) -> dict:
    d = form.cleaned_data
    return {"kind": d.get("basis_kind"), "number": d.get("basis_number"), "date": d.get("basis_date"),
            "title": d.get("basis_title", "")}


class HolderChangeForm(PropertyObjectForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("holder", "parent", "in_treasury"):
            self.fields.pop(name, None)
        self.basis_required = True
        _setup_basis(self)

    def changes(self) -> dict:
        result = {}
        for name, value in self.field_values().items():
            result[name] = value
        for code, value in self.attr_values().items():
            result[history.ATTR_PREFIX + code] = None if value in ("", None) else value
        return result


class HolderNewForm(PropertyObjectForm):
    right_kind = forms.ChoiceField(label="Вид права учреждения (предприятия)",
                                   choices=[(k.value, k.label) for k in ph.RIGHT_KINDS])

    def __init__(self, *args, holder=None, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("holder", "parent", "in_treasury"):
            self.fields.pop(name, None)
        self.fields["included_at"].label = "Дата принятия к учёту"
        self.fields["name"].required = True
        if holder is not None:
            self.fields["right_kind"].initial = ph.default_right_kind(holder, self.kind)
        self.basis_required = True
        _setup_basis(self)

    def changes(self) -> dict:
        result = {name: value for name, value in self.field_values().items() if value not in (None, "")}
        for code, value in self.attr_values().items():
            if value not in ("", None, False):
                result[history.ATTR_PREFIX + code] = value
        return result


class HolderValueForm(BasisForm):
    value_kind = forms.ChoiceField(label="Вид стоимости", choices=[(k.value, k.label) for k in ph.VALUE_KINDS])
    amount = forms.DecimalField(label="Сумма, руб.", max_digits=18, decimal_places=2, min_value=Decimal(0))
    depreciation = forms.DecimalField(label="Амортизация (износ), руб.", max_digits=18, decimal_places=2,
                                      min_value=Decimal(0), required=False)
    effective = forms.DateField(label="Дата определения стоимости", widget=DATE_WIDGET, initial=timezone.localdate)
    field_order = ["value_kind", "amount", "depreciation", "effective"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(self.field_order)
        style_fields(self)


class HolderDisposalForm(BasisForm):
    disposal_kind = forms.ChoiceField(label="Основание выбытия",
                                      choices=[(k.value, k.label) for k in ph.DISPOSAL_KINDS])
    effective = forms.DateField(label="Дата выбытия", widget=DATE_WIDGET, initial=timezone.localdate)
    field_order = ["disposal_kind", "effective"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(self.field_order)
        style_fields(self)


def _uploaded(request) -> list[tuple[str, bytes]]:
    files = request.FILES.getlist("files")
    if len(files) > ph.MAX_FILES:
        raise ph.HolderError(f"Не больше {ph.MAX_FILES} файлов к заявке")
    result = []
    for f in files:
        if f.size > ph.MAX_FILE_SIZE:
            raise ph.HolderError(f"Файл {f.name} больше 20 МБ")
        result.append((f.name, f.read()))
    return result


class RequestCreateView(CabinetView, FormView):
    template_name = "property/holder_request_form.html"
    required_action = "create"

    def setup_request(self):
        if hasattr(self, "kind"):
            return
        if not self.subjects().exists():
            raise PermissionDenied("Учётная запись не привязана к балансодержателю")
        src = self.request.POST if self.request.method == "POST" else self.request.GET
        self.kind = src.get("kind") or R.Kind.CHANGE
        if self.kind not in R.Kind.values:
            raise Http404
        self.obj = None
        self.object_kind = ""
        holders = list(self.subjects())
        if self.kind in (R.Kind.CHANGE, R.Kind.DISPOSAL, R.Kind.VALUE):
            pk = src.get("object")
            if not (pk and pk.isdigit()):
                if self.kind == R.Kind.VALUE:
                    raise Http404("Не выбран объект; для нескольких объектов — загрузка XLSX")
                raise Http404("Не выбран объект")
            self.obj = get_object_or_404(ph.own_objects(self.get_subsystem(), self.subjects()), pk=pk)
            if self.obj.status != PropertyObject.Status.ACTIVE:
                raise PermissionDenied("Объект исключён из реестра")
            owners = {r.holder_id for r in self.obj.rights.filter(date_to__isnull=True)} | {self.obj.holder_id}
            self.holder = next((s for s in holders if s.pk in owners), holders[0])
        else:
            self.object_kind = src.get("object_kind", "")
            choice = src.get("holder")
            self.holder = next((s for s in holders if str(s.pk) == choice), holders[0])

    def get_form_class(self):
        self.setup_request()
        if self.kind == R.Kind.CHANGE:
            return HolderChangeForm
        if self.kind == R.Kind.NEW:
            return HolderNewForm
        if self.kind == R.Kind.VALUE:
            return HolderValueForm
        return HolderDisposalForm

    def get_form_kwargs(self):
        self.setup_request()
        kwargs = super().get_form_kwargs()
        if self.kind == R.Kind.CHANGE:
            kwargs.update(subsystem=self.get_subsystem(), kind=self.obj.kind,
                          instance=PropertyObject.objects.get(pk=self.obj.pk))
        elif self.kind == R.Kind.NEW:
            kwargs.update(subsystem=self.get_subsystem(), kind=self.object_kind, holder=self.holder)
        return kwargs

    def get(self, request, *args, **kwargs):
        self.setup_request()
        if self.kind == R.Kind.NEW and self.object_kind not in PropertyObject.Kind.values:
            return self.render_to_response(self.get_context_data(pick_kind=True, form=None))
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.setup_request()
        if self.kind == R.Kind.NEW and self.object_kind not in PropertyObject.Kind.values:
            raise Http404("Не выбран вид объекта")
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        d = form.cleaned_data
        common = {"basis": _basis_of(form), "comment": d.get("comment", "")}
        try:
            common["files"] = _uploaded(self.request)
            if self.kind == R.Kind.CHANGE:
                req = ph.submit(self.get_subsystem(), self.request.user, self.holder, R.Kind.CHANGE, obj=self.obj,
                                changes=form.changes(), effective=d["effective_date"], **common)
            elif self.kind == R.Kind.NEW:
                req = ph.submit(self.get_subsystem(), self.request.user, self.holder, R.Kind.NEW,
                                object_kind=self.object_kind, right_kind=d["right_kind"], changes=form.changes(),
                                effective=d["included_at"], **common)
            elif self.kind == R.Kind.VALUE:
                req = ph.submit(self.get_subsystem(), self.request.user, self.holder, R.Kind.VALUE,
                                value_rows=[{"object": self.obj, "kind": d["value_kind"], "amount": d["amount"],
                                             "depreciation": d.get("depreciation")}],
                                effective=d["effective"], **common)
            else:
                req = ph.submit(self.get_subsystem(), self.request.user, self.holder, R.Kind.DISPOSAL, obj=self.obj,
                                disposal_kind=d["disposal_kind"], effective=d["effective"], **common)
        except ph.HolderError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Заявка № {req.number} направлена в департамент.")
        return redirect("property-holder-request", pk=req.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        titles = {
            R.Kind.CHANGE: "Заявка на изменение характеристик",
            R.Kind.VALUE: "Заявка на изменение стоимости",
            R.Kind.DISPOSAL: "Заявка на выбытие объекта",
            R.Kind.NEW: "Заявка на включение объекта в реестр",
        }
        groups = []
        if ctx.get("pick_kind"):
            for code, title in SUBSECTIONS.items():
                kinds = [(k, label) for k, label in PropertyObject.Kind.choices if subsection_for(k) == code]
                groups.append({"code": code, "title": title, "kinds": kinds})
        form = ctx.get("form")
        object_fields = attr_fields = basis_fields = other_fields = []
        if form is not None:
            basis_names = ["basis_kind", "basis_number", "basis_date", "basis_title", "comment"]
            basis_fields = [form[n] for n in basis_names if n in form.fields]
            if isinstance(form, PropertyObjectForm):
                object_fields = form.common_bound_fields()
                attr_fields = form.attr_bound_fields()
            skip = set(basis_names) | {f.name for f in object_fields} | {f.name for f in attr_fields}
            other_fields = [form[n] for n in form.fields if n not in skip]
        current_values = ph.latest_values(self.obj) if self.obj is not None and self.kind == R.Kind.VALUE else {}
        ctx.update(
            kind=self.kind,
            obj=self.obj,
            object_kind=self.object_kind,
            object_kind_label=PropertyObject.Kind(self.object_kind).label if self.object_kind in PropertyObject.Kind.values else "",
            holder=self.holder,
            page_title=titles[self.kind],
            groups=groups,
            object_fields=object_fields,
            attr_fields=attr_fields,
            basis_fields=basis_fields,
            other_fields=other_fields,
            current_values=list(current_values.values()),
            max_files=ph.MAX_FILES,
        )
        return ctx


class RequestDetailView(CabinetView, TemplateView):
    template_name = "property/holder_request_detail.html"

    def get_req(self) -> HolderRequest:
        if not hasattr(self, "req"):
            self.req = get_object_or_404(
                self.requests_qs().select_related("holder", "object", "author", "reviewer", "basis", "result_object"),
                pk=self.kwargs["pk"],
            )
        return self.req

    def get(self, request, *args, **kwargs):
        req = self.get_req()
        file_pk = request.GET.get("download", "")
        if file_pk:
            allowed = set(req.files.values_list("pk", flat=True)) | ({req.source_file_id} if req.source_file_id else set())
            if not file_pk.isdigit() or int(file_pk) not in allowed:
                raise Http404
            f = get_object_or_404(DocumentFile, pk=int(file_pk))
            return FileResponse(f.file.open("rb"), as_attachment=True, filename=f.file.name.rsplit("/", 1)[-1])
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        req = self.get_req()
        action = request.POST.get("action")
        comment = request.POST.get("comment", "")
        try:
            if action == "withdraw":
                if not self.subjects().filter(pk=req.holder_id).exists():
                    raise PermissionDenied
                self.require("create")
                ph.withdraw(req, request.user)
                messages.success(request, f"Заявка № {req.number} отозвана.")
            elif action in ("accept", "reject"):
                if not self.is_reviewer:
                    raise PermissionDenied
                if action == "accept":
                    req = ph.accept(req, request.user, comment)
                    messages.success(request, f"Заявка № {req.number} принята, сведения внесены в реестр.")
                else:
                    ph.reject(req, request.user, comment)
                    messages.success(request, f"Заявка № {req.number} отклонена.")
            else:
                raise Http404
        except ph.HolderError as exc:
            messages.error(request, str(exc))
        return redirect("property-holder-request", pk=req.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        req = self.get_req()
        comparison = ph.diff(req)
        ctx.update(
            req=req,
            page_title=f"Заявка балансодержателя № {req.number}",
            rows=comparison["rows"],
            stale=comparison["stale"],
            files=req.files.all(),
            can_review=self.is_reviewer and req.is_open,
            can_withdraw=req.is_open and self.can("create") and self.subjects().filter(pk=req.holder_id).exists(),
            can_registry=user_can(self.request.user, "P01", "view"),
            object_kind_label=PropertyObject.Kind(req.object_kind).label if req.object_kind else "",
            right_kind_label=PropertyRight.Kind(req.right_kind).label if req.right_kind else "",
            basis_kind_label=PropertyBasisDocument.Kind(req.basis_kind).label if req.basis_kind else "",
            disposal_label=PropertyDisposal.Kind(req.changes["kind"]).label if req.kind == R.Kind.DISPOSAL else "",
        )
        return ctx


# --- массовая подача стоимости ----------------------------------------------

class ValueUploadForm(BasisForm):
    holder = forms.ChoiceField(label="Балансодержатель")
    effective = forms.DateField(label="Стоимость определена на дату", widget=DATE_WIDGET)
    file = forms.FileField(label="Таблица XLSX")
    field_order = ["holder", "effective", "file"]

    def __init__(self, *args, holders=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["holder"].choices = [(str(h.pk), str(h)) for h in holders]
        if len(holders) <= 1:
            self.fields["holder"].required = False
            self.fields["holder"].widget = forms.HiddenInput()
        self.fields["effective"].initial = timezone.localdate().replace(month=1, day=1)
        self.fields["basis_kind"].initial = PropertyBasisDocument.Kind.OTHER
        self.fields["basis_title"].initial = "Бухгалтерская справка о стоимости основных средств"
        self.order_fields(self.field_order)
        style_fields(self)

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size > MAX_XLSX:
            raise forms.ValidationError("Файл больше 10 МБ")
        if not f.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Нужна таблица в формате XLSX")
        return f


class ValueUploadView(CabinetView, FormView):
    template_name = "property/cabinet_values.html"
    form_class = ValueUploadForm
    required_action = "create"
    page_title = "Стоимость объектов из XLSX"

    def holders(self):
        holders = list(self.subjects())
        if not holders:
            raise PermissionDenied("Учётная запись не привязана к балансодержателю")
        return holders

    def get(self, request, *args, **kwargs):
        if request.GET.get("template"):
            content = ph.value_template(self.get_subsystem(), self.subjects())
            response = HttpResponse(content, content_type=XLSX)
            response["Content-Disposition"] = f'attachment; filename="stoimost_{timezone.localdate():%Y%m%d}.xlsx"'
            return response
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["holders"] = self.holders()
        return kwargs

    def form_valid(self, form):
        holders = self.holders()
        d = form.cleaned_data
        holder = next((h for h in holders if str(h.pk) == d.get("holder")), holders[0])
        upload = d["file"]
        content = upload.read()
        rows, errors, skipped = ph.parse_values(self.get_subsystem(), [holder.pk], content)
        if errors:
            for error in errors[:50]:
                form.add_error(None, error)
            if len(errors) > 50:
                form.add_error(None, f"…и ещё ошибок: {len(errors) - 50}")
            return self.form_invalid(form)
        from delayu.services.property_docs import store_file

        try:
            source = store_file(self.get_subsystem(), self.request.user, title=upload.name, name=upload.name,
                                content=content, doc_type=DocumentFile.DocType.OTHER)
            req = ph.submit(self.get_subsystem(), self.request.user, holder, R.Kind.VALUE, value_rows=rows,
                            effective=d["effective"], basis=_basis_of(form), comment=d.get("comment", ""),
                            source_file=source)
        except ph.HolderError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        note = f" Строк без новой суммы: {skipped}." if skipped else ""
        messages.success(self.request, f"Заявка № {req.number}: стоимость по {len(rows)} строкам направлена в департамент.{note}")
        return redirect("property-holder-request", pk=req.pk)

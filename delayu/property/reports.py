"""P09 «Отчёты и формы»: каталог форм, формирование и выгрузка, конструктор выборок, регламентные отчёты.
P12: шаблоны печатных форм — загрузка, проверка, образец, редакции.
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.generic import FormView, TemplateView

from delayu.models import (
    Payment,
    PaymentRefund,
    PrintTemplateRevision,
    PropertyQuery,
    PropertyReportRun,
    PropertyReportSubscription,
)
from delayu.property.forms import style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_payment_forms as pforms
from delayu.services import property_query as pq
from delayu.services import property_report_schedule as sched
from delayu.services import property_reports as pr
from delayu.services import property_template_admin as ta
from delayu.services import property_templates as pt
from delayu.services.access import user_can

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
Sub = PropertyReportSubscription


def _file(content: bytes, name: str, content_type: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{_quote(name)}"
    return response


def _quote(name: str) -> str:
    return quote(name)


def _table_context(table: pr.Table) -> dict:
    numeric = [c.kind in ("money", "number", "int") for c in table.columns]
    totals = pr.display_totals(table)
    return {
        "table": table, "row_count": len(table.rows), "truncated": len(table.rows) > pr.PREVIEW_ROWS,
        "preview_limit": pr.PREVIEW_ROWS, "rows": [list(zip(r, numeric, strict=False)) for r in pr.display_rows(table)],
        "totals": list(zip(totals, numeric, strict=False)) if totals else None,
    }


class ReportsView(PropertyView):
    module_code = "P09"

    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied

    def module_ok(self, code: str) -> bool:
        return user_can(self.request.user, code, "view")

    def report_or_404(self, code: str) -> pr.Report:
        report = pr.REPORTS.get(code)
        if report is None:
            raise Http404
        if not self.module_ok(report.module):
            raise PermissionDenied
        return report

    def queries_qs(self):
        qs = PropertyQuery.objects.filter(subsystem=self.get_subsystem())
        if self.can("delete"):
            return qs
        org = self.get_membership().organization_id
        return qs.filter(Q(owner=self.request.user) | Q(shared=True, organization_id=org))

    def subscriptions_qs(self):
        qs = Sub.objects.filter(subsystem=self.get_subsystem())
        return qs if self.can("delete") else qs.filter(owner=self.request.user)


# --- Каталог ---------------------------------------------------------------------------------

class CatalogView(ReportsView, TemplateView):
    template_name = "property/reports.html"

    def _item(self, form: pr.Form) -> dict:
        item = {"title": form.title, "note": form.note, "deferred": form.deferred, "url": "", "kind": "deferred"}
        if form.report:
            report = pr.REPORTS[form.report]
            item.update(kind="report", available=self.module_ok(report.module),
                        url=reverse("property-report", args=[form.report]) + (f"?{pr.form_query(form)}" if form.preset else ""))
        elif form.url:
            try:
                url = reverse(form.url, args=form.url_args)
            except NoReverseMatch:
                url = ""
            item.update(kind="link", available=bool(url) and self.module_ok(form.module or "P09"),
                        url=url + (f"?{form.query}" if form.query else ""))
        return item

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        groups = [(title, [self._item(f) for f in forms_]) for title, forms_ in pr.CATALOG]
        total = sum(len(items) for _, items in groups)
        ready = sum(1 for _, items in groups for i in items if i["kind"] != "deferred")
        ctx.update(page_title="Отчёты и формы", groups=groups, total=total, ready=ready,
                   queries=self.queries_qs().select_related("owner")[:20],
                   subscriptions=self.subscriptions_qs().count(), can_admin_templates=user_can(self.request.user, "P12", "view"))
        return ctx


# --- Форма каталога ----------------------------------------------------------------------------

class ReportRunView(ReportsView, TemplateView):
    template_name = "property/report_run.html"

    def get(self, request, *args, **kwargs):
        self.report = self.report_or_404(kwargs["code"])
        self.values, self.raw, self.errors = pr.parse_params(self.report, request.GET)
        self.table = None
        wanted = request.GET.get("export") or request.GET.get("documents") or request.GET.get("run")
        if wanted and not self.errors:
            try:
                if request.GET.get("documents") and self.report.documents:
                    content = self.report.documents(self.get_subsystem(), self.values)
                    return _file(content, f"{self.report.code}_{timezone.localdate():%Y%m%d}.zip", "application/zip")
                self.table = self.report.build(self.get_subsystem(), self.values)
                fmt = request.GET.get("export")
                if fmt:
                    content, content_type = pr.export(self.table, fmt)
                    return _file(content, f"{self.report.code}_{timezone.localdate():%Y%m%d}.{fmt}", content_type)
            except pr.ReportError as exc:
                self.errors.append(str(exc))
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        params = []
        for p in self.report.params:
            value = self.raw.get(p.code, "")
            if p.kind == "date" and self.values.get(p.code):
                value = self.values[p.code].isoformat()
            params.append({"code": p.code, "label": p.label, "kind": p.kind, "value": value, "choices": p.choices})
        query = urlencode([(p["code"], p["value"]) for p in params])
        table = self.table
        ctx.update(page_title=self.report.title, report=self.report, params=params, errors=self.errors, table=table,
                   query=query, can_subscribe=self.can("create"))
        if table is not None:
            ctx.update(_table_context(table))
        return ctx


# --- Конструктор выборок -----------------------------------------------------------------------

class QueryBuilderView(ReportsView, TemplateView):
    template_name = "property/report_query.html"

    def entities(self):
        return [e for e in pq.ENTITIES.values() if self.module_ok(e.module)]

    def get(self, request, *args, **kwargs):
        if request.GET.get("q"):
            saved = get_object_or_404(self.queries_qs(), pk=request.GET["q"])
            return redirect(f"{reverse('property-report-query')}?{pq.spec_to_query(saved.entity, saved.spec)}&run=1&saved={saved.pk}")
        self.entity = pq.ENTITIES.get(request.GET.get("entity") or "")
        if self.entity is not None and not self.module_ok(self.entity.module):
            raise PermissionDenied
        self.table, self.error, self.spec = None, "", None
        if self.entity is not None:
            try:
                _, self.spec = pq.clean_spec(self.entity.code, pq.spec_from_query(request.GET))
                if request.GET.get("run") or request.GET.get("export"):
                    self.table = pq.run(self.get_subsystem(), self.entity.code, self.spec)
                    fmt = request.GET.get("export")
                    if fmt:
                        content, content_type = pr.export(self.table, fmt)
                        return _file(content, f"vyborka_{self.entity.code}_{timezone.localdate():%Y%m%d}.{fmt}", content_type)
            except pr.ReportError as exc:
                self.error = str(exc)
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        if action == "delete":
            saved = get_object_or_404(self.queries_qs(), pk=request.POST.get("pk"))
            if saved.owner_id != request.user.pk and not self.can("delete"):
                raise PermissionDenied
            saved.delete()
            messages.success(request, "Выборка удалена.")
            return redirect("property-report-query")
        self.require("create")
        entity_code = request.POST.get("entity") or ""
        entity = pq.ENTITIES.get(entity_code)
        if entity is None or not self.module_ok(entity.module):
            raise PermissionDenied
        name = (request.POST.get("name") or "").strip()[:255]
        try:
            _, spec = pq.clean_spec(entity_code, pq.spec_from_query(request.POST))
        except pr.ReportError as exc:
            messages.error(request, str(exc))
            return redirect(f"{reverse('property-report-query')}?entity={entity_code}")
        if not name:
            messages.error(request, "Укажите наименование выборки.")
            return redirect(f"{reverse('property-report-query')}?{pq.spec_to_query(entity_code, spec)}")
        existing = PropertyQuery.objects.filter(subsystem=self.get_subsystem(), owner=request.user, name=name).first()
        saved = existing or PropertyQuery(subsystem=self.get_subsystem(), owner=request.user, name=name)
        saved.entity, saved.spec = entity_code, spec
        saved.shared = bool(request.POST.get("shared"))
        saved.organization_id = self.get_membership().organization_id
        saved.save()
        messages.success(request, f"Выборка «{name}» {'обновлена' if existing else 'сохранена'}.")
        return redirect(f"{reverse('property-report-query')}?q={saved.pk}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        entity, spec = self.entity, self.spec or {}
        ctx.update(page_title="Конструктор выборок", entities=self.entities(), entity=entity, error=self.error,
                   saved=self.queries_qs().select_related("owner"), can_save=self.can("create"),
                   saved_pk=self.request.GET.get("saved", ""))
        if entity is not None:
            filters = list(spec.get("filters", []))
            filters += [{"field": "", "op": "", "value": ""}] * (pq.MAX_FILTERS - len(filters))
            ctx.update(
                fields=entity.fields, selected=spec.get("fields", []), filters=list(enumerate(filters)),
                ops=pq.OPS, group=spec.get("group", ""), sums=spec.get("sums", []),
                order=(spec.get("order") or "").lstrip("-"), desc=(spec.get("order") or "").startswith("-"),
                limit=spec.get("limit", 1000), numeric_fields=[f for f in entity.fields if f.kind in pq.NUMERIC],
                query=pq.spec_to_query(entity.code, spec),
                choice_fields={f.path: f.choices for f in entity.fields if f.kind == "choice"},
            )
        if self.table is not None:
            ctx.update(_table_context(self.table))
        return ctx


# --- Регламентные отчёты ---------------------------------------------------------------------

def _split_emails(text: str) -> list[str]:
    return [e.strip() for e in (text or "").replace(";", ",").replace("\n", ",").split(",") if e.strip()]


class SubscriptionForm(forms.ModelForm):
    class Meta:
        model = Sub
        fields = ["name", "fmt", "frequency", "run_hour", "weekday", "month_day", "recipients", "emails", "is_active"]
        widgets = {"emails": forms.Textarea(attrs={"rows": 2}), "recipients": forms.SelectMultiple(attrs={"size": 6})}

    def __init__(self, *args, subsystem, params_spec=(), initial_params=None, **kwargs):
        super().__init__(*args, **kwargs)
        users = sched.report_users(subsystem)
        self.fields["recipients"].queryset = self.fields["recipients"].queryset.model.objects.filter(pk__in=[u.pk for u in users])
        self.fields["recipients"].label_from_instance = lambda u: u.get_full_name() or u.username
        self.fields["run_hour"].help_text = "0–23, время сервера"
        self.fields["weekday"].help_text = "Для еженедельной рассылки"
        self.fields["month_day"].help_text = "Для ежемесячной рассылки; 29–31 — последний день короткого месяца"
        self.fields["emails"].help_text = "Через запятую; письмо уходит, если в подсистеме настроен почтовый транспорт"
        self.params_spec = params_spec
        initial_params = initial_params or {}
        for p in params_spec:
            choices = list(pr.DATE_TOKENS.items()) if p.kind == "date" else list(p.choices)
            value = initial_params.get(p.code, p.default)
            if p.kind == "date" and value not in pr.DATE_TOKENS:
                value = p.default if p.default in pr.DATE_TOKENS else "today"
            self.fields[f"p_{p.code}"] = forms.ChoiceField(label=p.label, choices=choices, initial=value)
        style_fields(self)

    def clean_run_hour(self):
        hour = self.cleaned_data["run_hour"]
        if hour > 23:
            raise ValidationError("Час — от 0 до 23")
        return hour

    def clean_emails(self):
        emails = _split_emails(self.cleaned_data.get("emails", ""))
        for e in emails:
            try:
                validate_email(e)
            except ValidationError as exc:
                raise ValidationError(f"Неверный адрес: {e}") from exc
        return ", ".join(emails)

    def clean(self):
        data = super().clean()
        freq = data.get("frequency")
        if freq == Sub.Frequency.WEEKLY and data.get("weekday") not in range(1, 8):
            self.add_error("weekday", "Укажите день недели от 1 (понедельник) до 7")
        if freq == Sub.Frequency.MONTHLY and data.get("month_day") not in range(1, 32):
            self.add_error("month_day", "Укажите число месяца от 1 до 31")
        if not data.get("recipients") and not data.get("emails"):
            raise ValidationError("Укажите хотя бы одного получателя")
        return data

    def params(self) -> dict:
        return {p.code: self.cleaned_data[f"p_{p.code}"] for p in self.params_spec}


class SubscriptionListView(ReportsView, TemplateView):
    template_name = "property/report_subscriptions.html"

    def post(self, request, *args, **kwargs):
        sub = get_object_or_404(self.subscriptions_qs(), pk=request.POST.get("pk"))
        action = request.POST.get("action")
        self.require("create")
        if action == "run":
            run = sched.run_subscription(sub, author=request.user)
            if run.status == PropertyReportRun.Status.OK:
                messages.success(request, f"Отчёт сформирован: строк {run.rows}. {run.delivery.get('mail', '')}".strip())
            else:
                messages.error(request, f"Отчёт не сформирован: {run.message}")
        elif action == "toggle":
            sub.is_active = not sub.is_active
            sub.next_run_at = sched.next_run(sub) if sub.is_active else None
            sub.save(update_fields=["is_active", "next_run_at"])
        elif action == "delete":
            sub.delete()
            messages.success(request, "Регламентный отчёт удалён.")
        return redirect("property-report-subscriptions")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subs = list(self.subscriptions_qs().select_related("owner", "query").prefetch_related("recipients"))
        for s in subs:
            s.source_title = s.query.name if s.query_id else getattr(pr.REPORTS.get(s.report_code), "title", s.report_code)
        runs = (PropertyReportRun.objects.filter(subscription__in=subs).select_related("subscription", "document")[:30])
        ctx.update(page_title="Регламентные отчёты", subscriptions=subs, runs=runs, can_change=self.can("change"))
        return ctx


class SubscriptionFormView(ReportsView, FormView):
    template_name = "property/report_subscription_form.html"
    form_class = SubscriptionForm

    def setup_source(self):
        self.sub = None
        if "pk" in self.kwargs:
            self.sub = get_object_or_404(self.subscriptions_qs(), pk=self.kwargs["pk"])
            report_code, query_pk = self.sub.report_code, self.sub.query_id
        else:
            report_code, query_pk = self.request.GET.get("report", ""), self.request.GET.get("query", "")
        self.query = self.report = None
        if query_pk:
            self.query = get_object_or_404(self.queries_qs(), pk=query_pk)
            entity = pq.ENTITIES.get(self.query.entity)
            if entity is None or not self.module_ok(entity.module):
                raise PermissionDenied
        else:
            self.report = self.report_or_404(report_code)

    def get(self, request, *args, **kwargs):
        self.require("change" if "pk" in kwargs else "create")
        self.setup_source()
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("change" if "pk" in kwargs else "create")
        self.setup_source()
        return super().post(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update(subsystem=self.get_subsystem(), instance=self.sub,
                      params_spec=self.report.params if self.report else (),
                      initial_params=self.sub.params if self.sub else {k: v for k, v in self.request.GET.items()})
        if self.sub is None:
            kwargs["initial"] = {"name": self.query.name if self.query else self.report.title,
                                 "recipients": [self.request.user.pk], "month_day": 1, "weekday": 1}
        return kwargs

    def form_valid(self, form):
        sub = form.save(commit=False)
        if self.sub is None:
            sub.subsystem, sub.owner = self.get_subsystem(), self.request.user
            sub.report_code = self.report.code if self.report else ""
            sub.query = self.query
        sub.params = form.params()
        sub.next_run_at = sched.next_run(sub) if sub.is_active else None
        sub.save()
        form.save_m2m()
        messages.success(self.request, f"Регламентный отчёт сохранён. Следующее формирование: "
                                       f"{timezone.localtime(sub.next_run_at):%d.%m.%Y %H:%M}." if sub.next_run_at else
                         "Регламентный отчёт сохранён (не действует).")
        return redirect("property-report-subscriptions")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Регламентный отчёт", sub=self.sub, report=self.report, query_obj=self.query,
                   param_fields=[ctx["form"][f"p_{p.code}"] for p in (self.report.params if self.report else ())])
        return ctx


class RunDownloadView(ReportsView, TemplateView):
    def get(self, request, *args, **kwargs):
        run = get_object_or_404(PropertyReportRun.objects.select_related("subscription", "document"),
                                pk=kwargs["pk"], subscription__subsystem=self.get_subsystem())
        sub = run.subscription
        allowed = self.can("delete") or sub.owner_id == request.user.pk or sub.recipients.filter(pk=request.user.pk).exists()
        module = (pq.ENTITIES[sub.query.entity].module if sub.query_id and sub.query.entity in pq.ENTITIES
                  else getattr(pr.REPORTS.get(sub.report_code), "module", "P09"))
        if not (allowed and self.module_ok(module)):
            raise PermissionDenied
        if run.document is None or not run.document.file:
            raise Http404
        return FileResponse(run.document.file.open("rb"), as_attachment=True,
                            filename=run.document.file.name.rsplit("/", 1)[-1])


# --- Печатные формы по платежам ------------------------------------------------------------------

class PaymentFormView(PropertyView, TemplateView):
    module_code = "P05"

    def get(self, request, *args, **kwargs):
        kind = kwargs["kind"]
        subsystem = self.get_subsystem()
        if kind == "query":
            payment = get_object_or_404(Payment, pk=kwargs["pk"], subsystem=subsystem)
            content, name = pforms.payment_query_docx(payment), f"Запрос_плательщику_{payment.doc_number or payment.pk}.docx"
        elif kind in ("refund", "order"):
            refund = get_object_or_404(PaymentRefund.objects.select_related("payment"), pk=kwargs["pk"],
                                       payment__subsystem=subsystem)
            builder = pforms.refund_request_docx if kind == "refund" else pforms.payment_order_docx
            prefix = "Заявка_на_возврат" if kind == "refund" else "Платёжное_поручение"
            content, name = builder(refund), f"{prefix}_{refund.number}.docx"
        else:
            raise Http404
        return _file(content, name, DOCX)


# --- P12: шаблоны печатных форм ----------------------------------------------------------------

class TemplatesView(PropertyView):
    module_code = "P12"

    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied

    def code_or_404(self, code: str) -> str:
        if code not in pt.BUILTIN:
            raise Http404
        return code


class TemplateListView(TemplatesView, TemplateView):
    template_name = "property/print_templates.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Шаблоны печатных форм", rows=ta.overview(self.get_subsystem()))
        return ctx


class TemplateUploadForm(forms.Form):
    file = forms.FileField(label="Файл шаблона (DOCX)")
    note = forms.CharField(label="Комментарий к редакции", max_length=255, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class TemplateDetailView(TemplatesView, TemplateView):
    template_name = "property/print_template_detail.html"

    def get(self, request, *args, **kwargs):
        code = self.code_or_404(kwargs["code"])
        subsystem = self.get_subsystem()
        what = request.GET.get("download")
        if what == "current":
            return _file(ta.current_bytes(subsystem, code), f"{code}.docx", DOCX)
        if what == "builtin":
            return _file(pt.BUILTIN[code][1](), f"{code}_встроенный.docx", DOCX)
        if what == "sample":
            content, _ = ta.sample(subsystem, code)
            return _file(content, f"{code}_образец.docx", DOCX)
        if what and what.isdigit():
            rev = get_object_or_404(PrintTemplateRevision, pk=what, template__subsystem=subsystem, template__code=code)
            return FileResponse(rev.file.open("rb"), as_attachment=True, filename=f"{code}_редакция_{rev.pk}.docx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        code = self.code_or_404(kwargs["code"])
        self.require("change")
        subsystem = self.get_subsystem()
        action = request.POST.get("action")
        try:
            if action == "upload":
                form = TemplateUploadForm(request.POST, request.FILES)
                if not form.is_valid():
                    messages.error(request, "Выберите файл DOCX.")
                    return redirect("property-print-template", code=code)
                upload = form.cleaned_data["file"]
                if upload.size > ta.MAX_SIZE:
                    raise ta.TemplateAdminError("Файл больше 5 МБ")
                warnings = ta.upload(subsystem, code, upload.read(), user=request.user, note=form.cleaned_data["note"])
                messages.success(request, "Шаблон загружен и уже используется при формировании документов.")
                for w in warnings:
                    messages.warning(request, w)
            elif action == "reset":
                ta.reset(subsystem, code, user=request.user)
                messages.success(request, "Восстановлен встроенный шаблон. Прежняя редакция сохранена.")
            elif action == "restore":
                rev = get_object_or_404(PrintTemplateRevision, pk=request.POST.get("revision"), template__subsystem=subsystem,
                                        template__code=code)
                for w in ta.restore(rev, user=request.user):
                    messages.warning(request, w)
                messages.success(request, "Редакция восстановлена.")
        except ta.TemplateAdminError as exc:
            messages.error(request, f"Шаблон не принят: {exc}")
        return redirect("property-print-template", code=code)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        code = kwargs["code"]
        subsystem = self.get_subsystem()
        tpl = ta.template_for(subsystem, code)
        try:
            _, context = ta.sample(subsystem, code)
            sample_error = ""
        except Exception as exc:  # noqa: BLE001 — показываем причину на экране, а не 500
            context, sample_error = None, str(exc)
        current = ta.current_bytes(subsystem, code)
        try:
            used = ta.labels(current)
            unknown = ta.unknown_labels(current, context) if context else []
        except Exception:  # noqa: BLE001 — повреждённый файл: метки не читаются
            used, unknown = [], []
        ctx.update(page_title=pt.BUILTIN[code][0], code=code, name=pt.BUILTIN[code][0], tpl=tpl,
                   revisions=tpl.property_revisions.select_related("author")[:20], form=TemplateUploadForm(),
                   available=ta.context_labels(context), used=used, unknown=unknown, has_sample=context is not None,
                   sample_error=sample_error, customized=ta.is_customized(subsystem, code), can_change=self.can("change"))
        return ctx

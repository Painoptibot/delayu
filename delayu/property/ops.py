"""Операционные экраны контура имущества: очередь работ, преобразования, план доходов, публикации."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property import PropertyObject
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_integrations import PropertyExchange
from delayu.models_property_ops import (
    PropertyEsuondBatch,
    PropertyHolderCampaign,
    PropertyInteragencyPacket,
    PropertyObjectTransform,
    PropertyOpsQueue,
    PropertyPublication,
    PropertyRevenuePlan,
    PropertySubjectWatch,
    PropertyTradeDeposit,
)
from delayu.models_property_trades import Auction, PrivatizationPlan
from delayu.property.base import audit
from delayu.property.casework import search, subjects_qs
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_holder as ph
from delayu.services import property_ops as ops_svc
from delayu.services import property_ops_actions as ops_actions
from delayu.services import property_ops_control as ctl_ops
from delayu.services import property_ops_esuond as esuond_svc
from delayu.services import property_ops_extra as extra_ops
from delayu.services import property_ops_finance as fin_ops
from delayu.services import property_ops_holder as holder_ops
from delayu.services import property_ops_legal as legal_ops
from delayu.services import property_ops_registry as reg_ops
from delayu.services.access import user_can

QK = PropertyOpsQueue.Kind
QS = PropertyOpsQueue.Status


def module_for_kind(kind: str) -> str:
    """Код модуля для права на операции по виду задачи очереди."""
    return {
        QK.EGRN_DIFF: "P01",
        QK.NO_CADASTRE: "P01",
        QK.DECISION_CONFLICT: "P13",
        QK.CONTRACT_GAP: "P03",
        QK.ACTUAL_USE: "P03",
        QK.LOST_PAYMENT: "P05",
        QK.INDEXATION: "P04",
        QK.FREE_FUND: "P01",
        QK.PUBLICATION: "P14",
        QK.SMP_REVIEW: "P01",
        QK.CONTROL_FOLLOWUP: "P15",
        QK.BANKRUPTCY: "P06",
        QK.FSSP: "P06",
        QK.RESTR_BREAK: "P06",
        QK.HOLDER_INV: "P08",
        QK.COST_MISMATCH: "P08",
        QK.APPEAL_SLA: "P16",
        QK.FAMILY_MATCH: "P20",
        QK.ESUOND: "P10",
        QK.INTERAGENCY: "P01",
    }.get(kind, "P01")


def can_change_item(user, kind: str) -> bool:
    return user_can(user, module_for_kind(kind), "change")


class OpsView(PropertyView):
    """Базовый класс операционных экранов (права/контур; шаблон подмешивается в наследниках)."""

    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied

    def require_module(self, code: str, action: str = "change") -> None:
        if not user_can(self.request.user, code, action):
            raise PermissionDenied

    def ensure_auth(self, request):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        return None

    def dispatch(self, request, *args, **kwargs):
        if (redir := self.ensure_auth(request)) is not None:
            return redir
        try:
            self.check_access()
        except PermissionDenied:
            # отказ до основного обработчика фиксируется так же, как в PropertySubsystemMixin
            audit(request, self.get_membership().subsystem, self.module_code, denied=True)
            raise
        return super().dispatch(request, *args, **kwargs)

    def check_access(self) -> None:
        """Проверка права на экран целиком (переопределяется в экранах с особыми условиями)."""

    def holder_subjects(self):
        """Внешний балансодержатель (без права удаления по P08): его субъекты; для сотрудников — None.

        Та же граница, что в кабинете балансодержателя (CabinetView.is_reviewer).
        """
        if not hasattr(self, "_ops_holder_subjects"):
            subjects = ph.holder_subjects(self.get_membership())
            restricted = subjects.exists() and not user_can(self.request.user, "P08", "delete")
            self._ops_holder_subjects = subjects if restricted else None
        return self._ops_holder_subjects


class OpsQueueView(OpsView, TemplateView):
    template_name = "property/ops_queue.html"
    paginate_by = 50
    page_title = "Очередь работ"

    def check_access(self) -> None:
        if not user_can(self.request.user, "P01", "view"):
            raise PermissionDenied

    def get_queryset(self):
        subsystem = self.get_subsystem()
        p = self.request.GET
        kind = p.get("kind", "")
        status = p.get("status", "open")
        mine = p.get("mine") == "1"
        if status == "open":
            qs = PropertyOpsQueue.objects.filter(subsystem=subsystem, status__in=(QS.OPEN, QS.IN_PROGRESS))
        elif status in QS.values:
            qs = PropertyOpsQueue.objects.filter(subsystem=subsystem, status=status)
        else:
            qs = PropertyOpsQueue.objects.filter(subsystem=subsystem)
        if kind in QK.values:
            qs = qs.filter(kind=kind)
        if mine:
            qs = qs.filter(assignee=self.request.user)
        q = (p.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(body__icontains=q))
        return qs.select_related(
            "object", "contract", "payment", "subject", "exchange", "assignee",
        ).order_by("-priority", "due_date", "pk")

    def get(self, request, *args, **kwargs):
        from django.core.paginator import Paginator

        qs = self.get_queryset()
        paginator = Paginator(qs, self.paginate_by)
        page = paginator.get_page(request.GET.get("page"))
        rows = list(page.object_list)
        for row in rows:
            row.allow_ops = can_change_item(request.user, row.kind)
        context = self.get_context_data(rows=rows, page_obj=page, paginator=paginator)
        return self.render_to_response(context)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        subsystem = self.get_subsystem()
        if action == "refresh":
            self.require("change")
            stats = ops_svc.refresh_all(subsystem, user=request.user)
            n = sum(v for k, v in stats.items() if isinstance(v, int) and k != "day")
            messages.success(request, f"Очередь обновлена ({n} отметок сканеров).")
            return redirect(self._redirect_url())
        pk = request.POST.get("item")
        if not pk or not pk.isdigit():
            messages.error(request, "Не выбрана задача.")
            return redirect(self._redirect_url())
        item = get_object_or_404(PropertyOpsQueue, pk=int(pk), subsystem=subsystem)
        if not can_change_item(request.user, item.kind):
            raise PermissionDenied
        try:
            if action == "take":
                ops_svc.take(item, request.user)
                messages.success(request, "Задача взята в работу.")
            elif action == "resolve":
                ops_svc.resolve(item, user=request.user, resolution=request.POST.get("resolution", ""))
                messages.success(request, "Задача закрыта.")
            elif action == "dismiss":
                ops_svc.resolve(item, user=request.user, resolution=request.POST.get("resolution", ""), dismiss=True)
                messages.success(request, "Задача отклонена.")
            elif action in ops_actions.ACTIONS:
                result = ops_actions.ACTIONS[action](item, user=request.user)
                number = getattr(result, "number", None)
                messages.success(request, f"Выполнено{': ' + number if number else ''}.")
            else:
                messages.error(request, "Неизвестное действие.")
        except ops_svc.PropertyOpsError as exc:
            messages.error(request, str(exc))
        return redirect(self._redirect_url())

    def _redirect_url(self):
        q = self.request.GET.urlencode()
        return reverse("property-ops-queue") + (f"?{q}" if q else "")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        p = self.request.GET
        ctx.update(
            counts=ops_svc.counts(subsystem),
            filters={"kind": p.get("kind", ""), "status": p.get("status", "open"), "mine": p.get("mine") == "1", "q": p.get("q", "")},
            kinds=QK.choices,
            statuses=QS.choices,
            can_change=self.can("change"),
            query_string=p.urlencode(),
        )
        if "rows" not in ctx:
            ctx["rows"] = list(self.get_queryset()[: self.paginate_by])
        return ctx


class EgrnQueueView(OpsQueueView):
    page_title = "Сверка ЕГРН"

    def _redirect_url(self):
        q = self.request.GET.urlencode()
        return reverse("property-ops-egrn") + (f"?{q}" if q else "")

    def get_queryset(self):
        return super().get_queryset().filter(kind=QK.EGRN_DIFF)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["egrn_mode"] = True
        for row in ctx.get("rows", []):
            if row.exchange_id and row.exchange.status == PropertyExchange.Status.ANSWERED:
                row.apply_url = reverse("property-integration", args=[row.exchange_id])
            else:
                row.apply_url = ""
        return ctx


class TransformView(OpsView):
    module_code = "P01"

    def transforms_qs(self):
        return PropertyObjectTransform.objects.filter(subsystem=self.get_subsystem())


class TransformForm(forms.Form):
    kind = forms.ChoiceField(label="Вид", choices=PropertyObjectTransform.Kind.choices)
    day = forms.DateField(label="Дата", widget=DATE_WIDGET)
    number = forms.CharField(label="Номер", max_length=32, required=False)
    note = forms.CharField(label="Основание", widget=forms.Textarea(attrs={"rows": 2}), required=False)
    sources = forms.CharField(
        label="Исходные объекты (реестровые номера через запятую)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    parts_json = forms.CharField(
        label="Части (JSON)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text='Например: [{"name": "Участок 1", "area": "1000"}]',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["day"].initial = timezone.localdate()
        style_fields(self)

    def clean_sources(self):
        raw = [s.strip() for s in self.cleaned_data["sources"].replace(";", ",").split(",") if s.strip()]
        if not raw:
            raise forms.ValidationError("Укажите хотя бы один исходный объект.")
        return raw

    def clean_parts_json(self):
        text = (self.cleaned_data.get("parts_json") or "").strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise forms.ValidationError("Некорректный JSON частей") from exc
        if not isinstance(data, list):
            raise forms.ValidationError("JSON должен быть массивом объектов")
        return data


class TransformListView(TransformView, ListView):
    template_name = "property/ops_transform_list.html"
    context_object_name = "transforms"
    paginate_by = 50
    page_title = "Преобразования объектов"

    def get_queryset(self):
        qs = self.transforms_qs().select_related("author")
        p = self.request.GET
        if p.get("status") in PropertyObjectTransform.Status.values:
            qs = qs.filter(status=p["status"])
        if p.get("kind") in PropertyObjectTransform.Kind.values:
            qs = qs.filter(kind=p["kind"])
        return search(qs, p.get("q"), "number", "note").order_by("-day", "-pk")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = self.can("change")
        ctx["statuses"] = PropertyObjectTransform.Status.choices
        ctx["kinds"] = PropertyObjectTransform.Kind.choices
        return ctx


class TransformCreateView(TransformView, FormView):
    template_name = "property/ops_transform_form.html"
    form_class = TransformForm
    page_title = "Новое преобразование"

    def form_valid(self, form):
        self.require("change")
        subsystem = self.get_subsystem()
        from delayu.property.casework import find_object

        source_ids = []
        for ref in form.cleaned_data["sources"]:
            obj = find_object(subsystem, ref)
            if obj is None:
                form.add_error("sources", f"Объект «{ref}» не найден.")
                return self.form_invalid(form)
            source_ids.append(obj.pk)
        try:
            tr = reg_ops.create_transform(
                subsystem,
                kind=form.cleaned_data["kind"],
                day=form.cleaned_data["day"],
                source_ids=source_ids,
                parts=form.cleaned_data["parts_json"],
                number=form.cleaned_data.get("number") or "",
                note=form.cleaned_data.get("note") or "",
                user=self.request.user,
            )
        except reg_ops.RegistryOpsError as exc:
            messages.error(self.request, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Проект преобразования {tr.number} создан.")
        return redirect("property-ops-transform-detail", pk=tr.pk)


class TransformDetailView(TransformView, TemplateView):
    template_name = "property/ops_transform_detail.html"
    # TemplateView обеспечивает get()
    page_title = "Преобразование"

    def get_object(self):
        return get_object_or_404(self.transforms_qs(), pk=self.kwargs["pk"])

    def post(self, request, *args, **kwargs):
        self.require("change")
        tr = self.get_object()
        action = request.POST.get("action")
        try:
            if action == "apply":
                reg_ops.apply_transform(tr, user=request.user)
                messages.success(request, "Преобразование исполнено в реестре.")
            else:
                messages.error(request, "Неизвестное действие.")
        except reg_ops.RegistryOpsError as exc:
            messages.error(request, str(exc))
        return redirect("property-ops-transform-detail", pk=tr.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        tr = self.get_object()
        subsystem = self.get_subsystem()
        sources = PropertyObject.objects.filter(subsystem=subsystem, pk__in=tr.source_ids or [])
        results = PropertyObject.objects.filter(subsystem=subsystem, pk__in=tr.result_ids or [])
        ctx.update(transform=tr, sources=sources, results=results, can_change=self.can("change"))
        return ctx


class RevenuePlanView(OpsView, TemplateView):
    module_code = "P09"
    template_name = "property/ops_revenue.html"
    page_title = "План неналоговых доходов"

    def check_access(self) -> None:
        if not user_can(self.request.user, "P09", "view") and not user_can(self.request.user, "P05", "view"):
            raise PermissionDenied

    def get_year(self) -> int:
        y = self.request.GET.get("year", "")
        if y.isdigit():
            return int(y)
        return timezone.localdate().year

    def post(self, request, *args, **kwargs):
        if not (user_can(request.user, "P09", "change") or user_can(request.user, "P05", "change")):
            raise PermissionDenied
        subsystem = self.get_subsystem()
        year = int(request.POST.get("year") or self.get_year())
        lines = []
        labels = request.POST.getlist("line_label")
        amounts = request.POST.getlist("line_amount")
        groups = request.POST.getlist("line_group")
        kbks = request.POST.getlist("line_kbk")
        for i, label in enumerate(labels):
            label = (label or "").strip()
            if not label:
                continue
            try:
                amount = Decimal((amounts[i] if i < len(amounts) else "0").replace(",", "."))
            except (InvalidOperation, IndexError):
                amount = Decimal(0)
            lines.append({
                "label": label,
                "amount": amount,
                "group": groups[i] if i < len(groups) else "",
                "kbk": kbks[i] if i < len(kbks) else "",
            })
        try:
            fin_ops.create_plan(subsystem, year, lines, user=request.user)
            messages.success(request, f"План на {year} г. сохранён.")
        except fin_ops.FinanceOpsError as exc:
            messages.error(request, str(exc))
        return redirect(reverse("property-ops-revenue") + f"?year={year}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        year = self.get_year()
        plan = PropertyRevenuePlan.objects.filter(subsystem=subsystem, year=year).first()
        lines = list(plan.lines.all()) if plan else []
        ctx.update(
            year=year,
            plan=plan,
            lines=lines,
            fact=fin_ops.revenue_fact(subsystem, year),
            can_change=user_can(self.request.user, "P09", "change") or user_can(self.request.user, "P05", "change"),
        )
        return ctx


class FreeFundView(OpsView, TemplateView):
    template_name = "property/ops_free_fund.html"
    page_title = "Свободный фонд казны"

    def check_access(self) -> None:
        if not (user_can(self.request.user, "P01", "view") or user_can(self.request.user, "P14", "view")):
            raise PermissionDenied

    def _rows(self):
        subsystem = self.get_subsystem()
        leased = set(
            LeaseContract.objects.filter(subsystem=subsystem, status=LeaseContract.Status.ACTIVE)
            .values_list("items__object_id", flat=True)
        )
        return PropertyObject.objects.filter(
            subsystem=subsystem,
            status=PropertyObject.Status.ACTIVE,
            in_treasury=True,
        ).exclude(pk__in=leased).select_related("holder").order_by("reg_number")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        rows = list(self._rows()[:500])
        ctx.update(
            rows=rows,
            total=len(rows),
            can_change=user_can(self.request.user, "P14", "change") or user_can(self.request.user, "P01", "change"),
        )
        return ctx


class PublicationsView(OpsView, TemplateView):
    module_code = "P14"
    template_name = "property/ops_publications.html"
    page_title = "Календарь публикаций"

    def get_queryset(self):
        qs = PropertyPublication.objects.filter(subsystem=self.get_subsystem()).select_related("assignee")
        p = self.request.GET
        if p.get("status") in PropertyPublication.Status.values:
            qs = qs.filter(status=p["status"])
        if p.get("kind") in PropertyPublication.Kind.values:
            qs = qs.filter(kind=p["kind"])
        return qs.order_by("due_date", "pk")

    def post(self, request, *args, **kwargs):
        self.require("change")
        pk = request.POST.get("pub")
        if not pk or not pk.isdigit():
            messages.error(request, "Не выбрана публикация.")
            return redirect("property-ops-publications")
        pub = get_object_or_404(PropertyPublication, pk=int(pk), subsystem=self.get_subsystem())
        day = parse_date(request.POST.get("published_at") or "") or timezone.localdate()
        url = (request.POST.get("url") or "").strip()
        try:
            extra_ops.mark_published(pub, day=day, url=url)
            messages.success(request, "Публикация отмечена.")
        except extra_ops.ExtraOpsError as exc:
            messages.error(request, str(exc))
        return redirect("property-ops-publications")

    def get(self, request, *args, **kwargs):
        pubs = list(self.get_queryset())
        ctx = self.get_context_data(publications=pubs)
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("publications", kwargs.get("publications") or list(self.get_queryset()))
        ctx.update(
            kinds=PropertyPublication.Kind.choices,
            statuses=PropertyPublication.Status.choices,
            can_change=self.can("change"),
            today=timezone.localdate(),
        )
        return ctx


class DepositForm(forms.Form):
    trade_number = forms.CharField(label="Номер торгов", max_length=64)
    applicant_name = forms.CharField(label="Заявитель", max_length=255)
    amount = forms.DecimalField(label="Сумма, руб.", max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    received_at = forms.DateField(label="Дата поступления", widget=DATE_WIDGET)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["received_at"].initial = timezone.localdate()
        style_fields(self)


class DepositsView(OpsView, TemplateView):
    module_code = "P14"
    template_name = "property/ops_deposits.html"
    page_title = "Задатки по торгам"

    def get_queryset(self):
        return PropertyTradeDeposit.objects.filter(subsystem=self.get_subsystem()).select_related("trade", "author")

    def post(self, request, *args, **kwargs):
        self.require("change")
        action = request.POST.get("action")
        subsystem = self.get_subsystem()
        if action == "create":
            form = DepositForm(request.POST)
            if not form.is_valid():
                for err in form.errors.values():
                    messages.error(request, "; ".join(err))
                return redirect("property-ops-deposits")
            trade = Auction.objects.filter(subsystem=subsystem, number=form.cleaned_data["trade_number"]).first()
            if trade is None:
                messages.error(request, "Торги не найдены.")
                return redirect("property-ops-deposits")
            try:
                extra_ops.deposit_receive(
                    subsystem, trade,
                    applicant_name=form.cleaned_data["applicant_name"],
                    amount=form.cleaned_data["amount"],
                    received_at=form.cleaned_data["received_at"],
                    user=request.user,
                )
                messages.success(request, "Задаток зарегистрирован.")
            except extra_ops.ExtraOpsError as exc:
                messages.error(request, str(exc))
        elif action in ("return", "keep") and request.POST.get("deposit", "").isdigit():
            dep = get_object_or_404(PropertyTradeDeposit, pk=int(request.POST["deposit"]), subsystem=subsystem)
            day = parse_date(request.POST.get("day") or "") or timezone.localdate()
            fn = extra_ops.deposit_return if action == "return" else extra_ops.deposit_keep
            try:
                fn(dep, day=day, note=request.POST.get("note", ""), user=request.user)
                messages.success(request, "Статус задатка обновлён.")
            except extra_ops.ExtraOpsError as exc:
                messages.error(request, str(exc))
        return redirect("property-ops-deposits")

    def get(self, request, *args, **kwargs):
        ctx = self.get_context_data(deposits=list(self.get_queryset().order_by("-received_at")))
        ctx["deposit_form"] = DepositForm()
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("deposits", [])
        ctx["can_change"] = self.can("change")
        return ctx


class WatchForm(forms.ModelForm):
    class Meta:
        model = PropertySubjectWatch
        fields = ["subject", "kind", "case_number", "stop_claims", "stop_indexation", "note", "started_at"]
        widgets = {"note": forms.Textarea(attrs={"rows": 2}), "started_at": DATE_WIDGET}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["subject"].queryset = subjects_qs(subsystem)
        self.fields["started_at"].initial = timezone.localdate()
        style_fields(self)


class SubjectWatchView(OpsView, TemplateView):
    module_code = "P06"
    template_name = "property/ops_watches.html"
    page_title = "Наблюдение за контрагентами"

    def get_queryset(self):
        qs = PropertySubjectWatch.objects.filter(subsystem=self.get_subsystem()).select_related("subject", "author")
        p = self.request.GET
        if p.get("status") in PropertySubjectWatch.Status.values:
            qs = qs.filter(status=p["status"])
        if p.get("kind") in PropertySubjectWatch.Kind.values:
            qs = qs.filter(kind=p["kind"])
        return search(qs, p.get("q"), "subject__name", "case_number", "note")

    def post(self, request, *args, **kwargs):
        self.require("change")
        action = request.POST.get("action")
        subsystem = self.get_subsystem()
        if action == "create":
            form = WatchForm(request.POST, subsystem=subsystem)
            if form.is_valid():
                try:
                    legal_ops.set_watch(subsystem, form.cleaned_data["subject"], user=request.user, **{
                        k: form.cleaned_data[k] for k in ("kind", "case_number", "stop_claims", "stop_indexation", "note", "started_at")
                    })
                    messages.success(request, "Наблюдение зарегистрировано.")
                except legal_ops.LegalOpsError as exc:
                    messages.error(request, str(exc))
            else:
                for err in form.errors.values():
                    messages.error(request, "; ".join(err))
        elif action == "close" and request.POST.get("watch", "").isdigit():
            watch = get_object_or_404(PropertySubjectWatch, pk=int(request.POST["watch"]), subsystem=subsystem)
            day = parse_date(request.POST.get("closed_at") or "") or timezone.localdate()
            try:
                legal_ops.clear_watch(watch, day=day, user=request.user)
                messages.success(request, "Наблюдение снято.")
            except legal_ops.LegalOpsError as exc:
                messages.error(request, str(exc))
        return redirect("property-ops-watches")

    def get(self, request, *args, **kwargs):
        ctx = self.get_context_data(watches=list(self.get_queryset().order_by("-started_at")))
        ctx["watch_form"] = WatchForm(subsystem=self.get_subsystem())
        ctx["kinds"] = PropertySubjectWatch.Kind.choices
        ctx["statuses"] = PropertySubjectWatch.Status.choices
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("watches", [])
        ctx["can_change"] = self.can("change")
        return ctx


class LegalCaseView(OpsView, TemplateView):
    module_code = "P06"
    template_name = "property/ops_legal_case.html"
    page_title = "Хронология контрагента"

    def get_subject(self):
        return get_object_or_404(subjects_qs(self.get_subsystem()), pk=self.kwargs["subject"])

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subject = self.get_subject()
        ctx.update(subject=subject, timeline=legal_ops.legal_timeline(subject))
        return ctx


class HolderCampaignListView(OpsView, TemplateView):
    module_code = "P08"
    template_name = "property/ops_campaigns.html"
    context_object_name = "campaigns"
    paginate_by = 30
    page_title = "Инвентаризация балансодержателей"

    def get_queryset(self):
        qs = PropertyHolderCampaign.objects.filter(subsystem=self.get_subsystem())
        subjects = self.holder_subjects()
        if subjects is not None:
            qs = qs.filter(items__holder__in=subjects).distinct()
        return qs.order_by("-year", "-pk")

    def post(self, request, *args, **kwargs):
        self.require("change")
        if self.holder_subjects() is not None:
            raise PermissionDenied
        year_s = request.POST.get("year", "")
        deadline_s = request.POST.get("deadline", "")
        if not year_s.isdigit():
            messages.error(request, "Укажите год кампании.")
            return redirect("property-ops-campaigns")
        deadline = parse_date(deadline_s) or timezone.localdate()
        try:
            holder_ops.open_campaign(self.get_subsystem(), int(year_s), deadline, user=request.user)
            messages.success(request, "Кампания открыта, список объектов сформирован.")
        except holder_ops.HolderOpsError as exc:
            messages.error(request, str(exc))
        return redirect("property-ops-campaigns")

    def get(self, request, *args, **kwargs):
        from django.core.paginator import Paginator

        qs = self.get_queryset()
        paginator = Paginator(qs, self.paginate_by)
        page = paginator.get_page(request.GET.get("page"))
        ctx = self.get_context_data(campaigns=list(page.object_list), page_obj=page, paginator=paginator)
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("campaigns", list(self.get_queryset()[: self.paginate_by]))
        ctx["can_change"] = self.can("change") and self.holder_subjects() is None
        ctx["default_year"] = timezone.localdate().year
        return ctx


class HolderCampaignDetailView(OpsView, TemplateView):
    module_code = "P08"
    template_name = "property/ops_campaign_detail.html"
    page_title = "Кампания инвентаризации"

    def get_campaign(self):
        qs = PropertyHolderCampaign.objects.filter(subsystem=self.get_subsystem())
        subjects = self.holder_subjects()
        if subjects is not None:
            qs = qs.filter(items__holder__in=subjects).distinct()
        return get_object_or_404(qs, pk=self.kwargs["pk"])

    def get_items(self, campaign):
        qs = campaign.items.select_related("object", "holder")
        subjects = self.holder_subjects()
        if subjects is not None:
            qs = qs.filter(holder__in=subjects)
        return qs.order_by("holder__name", "object__reg_number")

    def post(self, request, *args, **kwargs):
        self.require("change")
        campaign = self.get_campaign()
        item_id = request.POST.get("item", "")
        if not item_id.isdigit():
            messages.error(request, "Не выбрана позиция.")
            return redirect("property-ops-campaign-detail", pk=campaign.pk)

        # Внешний балансодержатель видит и отвечает только по своим позициям: чужие — 404.
        item = get_object_or_404(self.get_items(campaign), pk=int(item_id))
        try:
            bal = request.POST.get("reported_balance") or None
            res = request.POST.get("reported_residual") or None
            holder_ops.record_answer(
                item,
                reported_balance=Decimal(bal) if bal not in (None, "") else None,
                reported_residual=Decimal(res) if res not in (None, "") else None,
                note=request.POST.get("note", ""),
                user=request.user,
            )
            messages.success(request, "Ответ зафиксирован.")
        except (holder_ops.HolderOpsError, InvalidOperation) as exc:
            messages.error(request, str(exc))
        return redirect("property-ops-campaign-detail", pk=campaign.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        campaign = self.get_campaign()
        ctx.update(campaign=campaign, items=self.get_items(campaign), can_change=self.can("change"))
        return ctx


class InteragencyListView(OpsView, TemplateView):
    template_name = "property/ops_interagency.html"
    page_title = "Межведомственные пакеты"

    def check_access(self) -> None:
        if not (user_can(self.request.user, "P01", "view") or user_can(self.request.user, "P19", "view")):
            raise PermissionDenied

    def get_queryset(self):
        return PropertyInteragencyPacket.objects.filter(subsystem=self.get_subsystem()).select_related("object", "subject")

    def post(self, request, *args, **kwargs):
        if not (user_can(request.user, "P01", "change") or user_can(request.user, "P19", "change")):
            raise PermissionDenied
        kind = request.POST.get("kind", PropertyInteragencyPacket.Kind.OTHER)
        title = (request.POST.get("title") or "").strip() or "Межведомственный пакет"
        subsystem = self.get_subsystem()
        obj = None
        ref = (request.POST.get("object") or "").strip()
        if ref:
            from delayu.property.casework import find_object
            obj = find_object(subsystem, ref)
        try:
            extra_ops.start_interagency_packet(subsystem, kind=kind, title=title, user=request.user, object=obj)
            messages.success(request, "Пакет создан.")
        except extra_ops.ExtraOpsError as exc:
            messages.error(request, str(exc))
        return redirect("property-ops-interagency")

    def get(self, request, *args, **kwargs):
        packets = list(self.get_queryset().order_by("-created_at"))
        ctx = self.get_context_data(packets=packets)
        ctx["kinds"] = PropertyInteragencyPacket.Kind.choices
        ctx["can_change"] = user_can(request.user, "P01", "change") or user_can(request.user, "P19", "change")
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("packets", [])
        return ctx


class InteragencyDetailView(OpsView, TemplateView):
    template_name = "property/ops_interagency_detail.html"
    # detail
    page_title = "Межведомственный пакет"

    def check_access(self) -> None:
        if not (user_can(self.request.user, "P01", "view") or user_can(self.request.user, "P19", "view")):
            raise PermissionDenied

    def get_packet(self):
        return get_object_or_404(
            PropertyInteragencyPacket.objects.filter(subsystem=self.get_subsystem()),
            pk=self.kwargs["pk"],
        )

    def post(self, request, *args, **kwargs):
        if not (user_can(request.user, "P01", "change") or user_can(request.user, "P19", "change")):
            raise PermissionDenied
        packet = self.get_packet()
        if request.POST.get("action") == "poll":
            try:
                extra_ops.poll_interagency_updates(packet)
                messages.success(request, "Запросы обновлены.")
            except extra_ops.ExtraOpsError as exc:
                messages.error(request, str(exc))
        return redirect("property-ops-interagency-detail", pk=packet.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        packet = self.get_packet()
        ctx.update(
            packet=packet,
            requests=packet.requests or [],
            can_change=user_can(self.request.user, "P01", "change") or user_can(self.request.user, "P19", "change"),
        )
        return ctx


class EsuondView(OpsView, TemplateView):
    module_code = "P10"
    template_name = "property/ops_esuond.html"
    page_title = "Обмен с ЕСУОНД"

    def get_queryset(self):
        return PropertyEsuondBatch.objects.filter(subsystem=self.get_subsystem()).select_related("author")

    def post(self, request, *args, **kwargs):
        self.require("change")
        action = request.POST.get("action")
        subsystem = self.get_subsystem()
        if action == "export":
            batch = esuond_svc.build_export(subsystem)
            messages.success(request, f"Черновик пакета №{batch.pk} сформирован.")
        elif action == "send" and request.POST.get("batch", "").isdigit():
            batch = get_object_or_404(PropertyEsuondBatch, pk=int(request.POST["batch"]), subsystem=subsystem)
            try:
                esuond_svc.send_batch(batch, user=request.user)
                messages.success(request, "Пакет отмечен как отправленный.")
            except esuond_svc.EsuondOpsError as exc:
                messages.error(request, str(exc))
        return redirect("property-ops-esuond")

    def get(self, request, *args, **kwargs):
        batches = list(self.get_queryset().order_by("-created_at")[:100])
        ctx = self.get_context_data(batches=batches)
        ctx["can_change"] = self.can("change")
        return self.render_to_response(ctx)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("batches", [])
        return ctx


class ControlRisksView(OpsView, TemplateView):
    module_code = "P15"
    template_name = "property/ops_risks.html"
    page_title = "Риски контроля"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        risks = ctl_ops.plan_risks(self.get_subsystem())
        ctx.update(risks=risks[:200], total=len(risks))
        return ctx


class PrivatizationProgressView(OpsView, TemplateView):
    module_code = "P14"
    template_name = "property/ops_privatization.html"
    page_title = "Ход приватизации"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.models_property_trades import PrivatizationItem

        plan = PrivatizationPlan.objects.filter(subsystem=self.get_subsystem()).order_by("-year_from").first()
        if plan:
            progress = extra_ops.privatization_progress(plan)
            ctx["progress"] = progress
            ctx["plan"] = plan
            ctx["status_rows"] = [
                {"code": code, "label": label, "count": progress["by_status"].get(code, 0)}
                for code, label in PrivatizationItem.Status.choices
            ]
        else:
            ctx["progress"] = None
            ctx["plan"] = None
            ctx["status_rows"] = []
        ctx["can_change"] = self.can("change")
        return ctx
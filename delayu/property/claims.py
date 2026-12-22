"""Претензионно-исковая работа (P06): должники, претензии, иски, заседания, решения, исполнение, реструктуризация."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import DetailView, FormView, ListView, TemplateView, View

from delayu.models_property_claims import (
    Claim,
    ClaimBatch,
    CourtDecision,
    CourtHearing,
    DebtorList,
    Enforcement,
    Lawsuit,
    Restructuring,
)
from delayu.models_property_contracts import LeaseContract
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_claims as pc
from delayu.services.property_debt import LIVE
from delayu.services.property_penalty import PenaltyError
from delayu.services.property_settlement import GROUPS

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DATETIME_WIDGET = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
ERRORS = (pc.ClaimError, PenaltyError)


def _file(content: bytes, content_type: str, name: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


def _parse_date(value, default):
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return default


def _decimal(value, default=Decimal(0)) -> Decimal:
    try:
        return Decimal(str(value).replace(" ", "").replace(",", ".")) if value not in (None, "") else default
    except ArithmeticError:
        return default


def _groups():
    return [(code, label) for code, (label, _) in GROUPS.items()]


def _lawyers():
    return get_user_model().objects.filter(is_active=True).order_by("last_name", "username")


class ClaimsView(PropertyView):
    module_code = "P06"

    def claims_qs(self):
        return Claim.objects.filter(subsystem=self.get_subsystem())

    def lawsuits_qs(self):
        return Lawsuit.objects.filter(subsystem=self.get_subsystem())

    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied


# --- реестр должников ----------------------------------------------------------------------

class DebtorsView(ClaimsView, TemplateView):
    template_name = "property/claims_debtors.html"
    paginate_by = 50

    def get_params(self):
        g = self.request.GET
        return {
            "on_date": _parse_date(g.get("on_date"), timezone.localdate()),
            "min_debt": _decimal(g.get("min_debt")),
            "min_days": int(g.get("min_days")) if (g.get("min_days") or "").isdigit() else 0,
            "group": g.get("group") if g.get("group") in GROUPS else "",
            "contract_kind": g.get("contract_kind") if g.get("contract_kind") in LeaseContract.Kind.values else "",
            "q": (g.get("q") or "").strip(),
        }

    def rows(self, params):
        return pc.debtors(self.get_subsystem(), params["on_date"], min_debt=params["min_debt"], min_days=params["min_days"],
                          group=params["group"], contract_kind=params["contract_kind"], q=params["q"])

    def get(self, request, *args, **kwargs):
        params = self.get_params()
        if request.GET.get("export") == "xlsx":
            return _file(pc.debtors_xlsx(self.rows(params), params["on_date"]), XLSX,
                         f"dolzhniki_{params['on_date']:%Y%m%d}.xlsx")
        if params["min_days"]:
            rows = self.rows(params)
            self.data = {"rows": rows, "count": len(rows), "debt": sum((r["debt"] for r in rows), Decimal(0)),
                         "penalty": sum((r["penalty"] for r in rows), Decimal(0)), "page_obj": None}
        else:
            self.data = pc.debtors_page(self.get_subsystem(), params["on_date"], page=request.GET.get("page") or 1,
                                        per_page=self.paginate_by, min_debt=params["min_debt"], group=params["group"],
                                        contract_kind=params["contract_kind"], q=params["q"])
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("create")
        params = self.get_params()
        action = request.POST.get("action")
        if action == "save":
            dl = pc.save_debtor_list(self.get_subsystem(), params["on_date"], self.rows(params),
                                     {k: str(v) for k, v in params.items()}, user=request.user)
            messages.success(request, f"{dl} сохранён: {dl.count} должников.")
            return redirect(f"{request.path}?{request.GET.urlencode()}")
        if action == "claims":
            if request.POST.get("scope") == "all":
                ids = [r["contract"].pk for r in self.rows(params)]
            else:
                ids = [int(i) for i in request.POST.getlist("contract") if i.isdigit()]
            contracts = list(LeaseContract.objects.filter(subsystem=self.get_subsystem(), pk__in=ids, status__in=LIVE)
                             .select_related("tenant").order_by("number"))
            if not contracts:
                messages.error(request, "Отметьте договоры, по которым нужно сформировать претензии.")
                return redirect(f"{request.path}?{request.GET.urlencode()}")
            due_days = int(request.POST.get("due_days") or pc.CLAIM_DUE_DAYS)
            delivery = request.POST.get("delivery") if request.POST.get("delivery") in Claim.Delivery.values else Claim.Delivery.POST
            batch = pc.mass_claims(self.get_subsystem(), contracts, on_date=params["on_date"], due_days=max(due_days, 1),
                                   delivery=delivery, user=request.user, min_total=_decimal(request.POST.get("min_total")))
            messages.success(request, f"Сформировано претензий: {batch.count}, пропущено: {len(batch.skipped)}.")
            return redirect("property-claim-batch", pk=batch.pk)
        return redirect(request.get_full_path())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        params = self.get_params()
        query = self.request.GET.copy()
        query.pop("page", None)
        page_query = query.urlencode()
        query["export"] = "xlsx"
        data = self.data
        rows, page_obj = data["rows"], data["page_obj"]
        ctx.update(
            page_title="Реестр должников", rows=rows, params=params, groups=_groups(), kinds=LeaseContract.Kind.choices,
            deliveries=Claim.Delivery.choices, due_days=pc.CLAIM_DUE_DAYS, export_query=query.urlencode(),
            total_count=data["count"], total_debt=data["debt"],
            total_penalty=data["penalty"] if "penalty" in data else sum((r["penalty"] for r in rows), Decimal(0)),
            penalty_scope_page=page_obj is not None and page_obj.paginator.num_pages > 1,
            page_obj=page_obj, paginator=page_obj.paginator if page_obj else None,
            is_paginated=bool(page_obj and page_obj.paginator.num_pages > 1), query_string=page_query,
            penalty_errors=sorted({r["penalty_error"] for r in rows if r.get("penalty_error")}),
            saved=DebtorList.objects.filter(subsystem=self.get_subsystem())[:5], can_create=self.can("create"),
        )
        return ctx


# --- претензии -----------------------------------------------------------------------------

class ClaimListView(ClaimsView, ListView):
    template_name = "property/claims_list.html"
    context_object_name = "claims"
    paginate_by = 50

    def get_queryset(self):
        qs = self.claims_qs().select_related("contract", "tenant", "correspondence")
        g = self.request.GET
        if g.get("status") == "open":
            qs = qs.filter(status__in=Claim.OPEN)
        elif g.get("status") == "overdue":
            qs = qs.filter(status__in=Claim.WAITING, due_date__lt=timezone.localdate())
        elif g.get("status") in Claim.Status.values:
            qs = qs.filter(status=g["status"])
        if g.get("batch", "").isdigit():
            qs = qs.filter(batch_id=int(g["batch"]))
        q = (g.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(contract__number__icontains=q) | Q(tenant__name__icontains=q)
                           | Q(tenant__inn=q) | Q(tracking=q))
        return qs

    def post(self, request, *args, **kwargs):
        self.require("change")
        if request.POST.get("action") == "check":
            stats = pc.check_claims(self.get_subsystem())
            messages.success(request, f"Проверено претензий: {stats['checked']}; исполнено: {stats['paid']}, частично: "
                                      f"{stats['partial']}, не исполнено в срок: {stats['expired']}.")
        return redirect(request.get_full_path())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        stats = dict(self.claims_qs().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            page_title="Претензии", status_cards=[(c, label, stats.get(c, 0)) for c, label in Claim.Status.choices],
            overdue=self.claims_qs().filter(status__in=Claim.WAITING, due_date__lt=timezone.localdate()).count(),
            statuses=Claim.Status.choices, filters=self.request.GET, query_string=query.urlencode(),
            batches=ClaimBatch.objects.filter(subsystem=self.get_subsystem())[:10], can_change=self.can("change"),
            today=timezone.localdate(),
        )
        return ctx


class ClaimCreateView(ClaimsView, View):
    """Претензия по одному договору — из карточки договора."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.require("create")
        contract = get_object_or_404(LeaseContract, subsystem=self.get_subsystem(), pk=kwargs["contract"])
        on_date = _parse_date(request.POST.get("on_date"), timezone.localdate())
        try:
            claim = pc.create_claim(contract, on_date=on_date, user=request.user)
        except ERRORS as exc:
            messages.error(request, str(exc))
            return redirect(f"{reverse('property-contract-detail', args=[contract.pk])}?tab=claims")
        messages.success(request, f"{claim} сформирована и зарегистрирована как исходящий документ.")
        return redirect("property-claim-detail", pk=claim.pk)


class ClaimDetailView(ClaimsView, DetailView):
    template_name = "property/claim_detail.html"
    context_object_name = "claim"

    def get_queryset(self):
        return self.claims_qs().select_related("contract", "tenant", "batch", "correspondence", "author", "document")

    def get(self, request, *args, **kwargs):
        claim = self.get_object()
        doc = request.GET.get("doc")
        if doc == "docx":
            return _file(pc.claim_docx(claim), DOCX, f"pretenziya_{claim.number}.docx")
        if doc == "calc":
            return _file(pc.calc_xlsx(claim), XLSX, f"raschet_{claim.number}.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("change")
        claim = self.get_object()
        p = request.POST
        action = p.get("action")
        today = timezone.localdate()
        try:
            if action == "sent":
                pc.mark_sent(claim, sent_at=_parse_date(p.get("day"), today), tracking=p.get("tracking") or "",
                             delivery=p.get("delivery") if p.get("delivery") in Claim.Delivery.values else None)
                messages.success(request, f"Отмечено направление. Срок исполнения — до {claim.due_date:%d.%m.%Y}.")
            elif action == "delivered":
                pc.mark_delivered(claim, delivered_at=_parse_date(p.get("day"), today))
                messages.success(request, "Отмечено получение претензии должником.")
            elif action == "answer":
                if not (p.get("answer") or "").strip():
                    raise pc.ClaimError("Укажите содержание ответа")
                pc.record_answer(claim, answered_at=_parse_date(p.get("day"), today), answer=p["answer"])
                messages.success(request, "Ответ должника записан.")
            elif action == "check":
                pc.check_claim(claim)
                messages.info(request, f"Исполнение проверено: оплачено после претензии {claim.paid_after} руб., "
                                       f"статус — «{claim.get_status_display()}».")
            elif action == "cancel":
                if not (p.get("reason") or "").strip():
                    raise pc.ClaimError("Укажите причину отзыва")
                pc.cancel_claim(claim, reason=p["reason"].strip())
                messages.warning(request, "Претензия отозвана.")
        except ERRORS as exc:
            messages.error(request, str(exc))
        return redirect("property-claim-detail", pk=claim.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        claim = self.object
        unpaid, pen = pc._calc_rows(claim.calc)
        ctx.update(
            page_title=str(claim), unpaid=unpaid, penalty_rows=pen, deliveries=Claim.Delivery.choices,
            lawsuits=claim.lawsuits.all(), today=timezone.localdate(), can_change=self.can("change"),
            can_create=self.can("create"), waiting=claim.status in Claim.WAITING,
            paid_now=pc.paid_since(claim.contract, claim.on_date),
        )
        return ctx


class BatchDetailView(ClaimsView, DetailView):
    template_name = "property/claim_batch.html"
    context_object_name = "batch"

    def get_queryset(self):
        return ClaimBatch.objects.filter(subsystem=self.get_subsystem()).select_related("author")

    def get(self, request, *args, **kwargs):
        batch = self.get_object()
        export = request.GET.get("export")
        if export == "zip":
            return _file(pc.batch_zip(batch), "application/zip", f"pretenzii_{batch.pk}.zip")
        if export == "registry":
            claims = list(batch.claims.select_related("contract", "tenant", "correspondence"))
            return _file(pc.mail_registry_xlsx(claims), XLSX, f"reestr_otpravki_{batch.pk}.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.require("change")
        batch = self.get_object()
        if request.POST.get("action") == "sent":
            day = _parse_date(request.POST.get("day"), timezone.localdate())
            n = 0
            for claim in batch.claims.filter(status=Claim.Status.DRAFT):
                pc.mark_sent(claim, sent_at=day, tracking=request.POST.get(f"tracking_{claim.pk}") or "")
                n += 1
            messages.success(request, f"Отмечено направление {n} претензий {day:%d.%m.%Y}.")
        return redirect("property-claim-batch", pk=batch.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title=str(self.object), claims=self.object.claims.select_related("contract", "tenant", "correspondence"),
                   today=timezone.localdate(), can_change=self.can("change"))
        return ctx


# --- иски ----------------------------------------------------------------------------------

class LawsuitListView(ClaimsView, ListView):
    template_name = "property/lawsuits_list.html"
    context_object_name = "lawsuits"
    paginate_by = 50

    def get_queryset(self):
        qs = self.lawsuits_qs().select_related("contract", "defendant", "lawyer")
        g = self.request.GET
        if g.get("status") == "active":
            qs = qs.filter(status__in=Lawsuit.ACTIVE)
        elif g.get("status") in Lawsuit.Status.values:
            qs = qs.filter(status=g["status"])
        if g.get("court_kind") in Lawsuit.CourtKind.values:
            qs = qs.filter(court_kind=g["court_kind"])
        if g.get("lawyer", "").isdigit():
            qs = qs.filter(lawyer_id=int(g["lawyer"]))
        q = (g.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(case_number__icontains=q) | Q(contract__number__icontains=q)
                           | Q(defendant__name__icontains=q) | Q(defendant__inn=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        stats = dict(self.lawsuits_qs().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        query = self.request.GET.copy()
        query.pop("page", None)
        today = timezone.localdate()
        ctx.update(
            page_title="Иски", status_cards=[(c, label, stats.get(c, 0)) for c, label in Lawsuit.Status.choices],
            statuses=Lawsuit.Status.choices, court_kinds=Lawsuit.CourtKind.choices, lawyers=_lawyers(),
            filters=self.request.GET, query_string=query.urlencode(), can_create=self.can("create"),
            upcoming=CourtHearing.objects.filter(lawsuit__subsystem=self.get_subsystem(),
                                                 starts_at__date__range=(today, today + timedelta(days=14)))
            .select_related("lawsuit", "lawsuit__defendant")[:10],
            ready=self.claims_qs().filter(Q(status__in=(Claim.Status.EXPIRED, Claim.Status.PARTIAL))
                                          | Q(status__in=Claim.WAITING, due_date__lt=today))
            .select_related("contract", "tenant")[:10],
        )
        return ctx


class LawsuitForm(forms.Form):
    on_date = forms.DateField(label="Расчёт на дату", widget=DATE_WIDGET)
    claim = forms.ModelChoiceField(label="Претензия", queryset=Claim.objects.none(), required=False,
                                   help_text="Для организаций и ИП обязательна; по умолчанию — последняя по договору")
    court_kind = forms.ChoiceField(label="Суд", choices=[("", "Определить по ответчику"), *Lawsuit.CourtKind.choices],
                                   required=False)
    court_name = forms.CharField(label="Наименование суда", max_length=255, required=False,
                                 help_text="Пусто — по подсудности: арбитражный суд края или районный суд")
    procedure = forms.ChoiceField(label="Порядок", choices=Lawsuit.Procedure.choices)
    other = forms.DecimalField(label="Иные требования, руб.", max_digits=18, decimal_places=2, min_value=0, required=False)
    duty_exempt = forms.BooleanField(label="Истец освобождён от госпошлины (пп. 1.1 п. 1 ст. 333.37 НК РФ)", required=False,
                                     initial=True)
    penalty_until_paid = forms.BooleanField(label="Требовать пени по день фактической оплаты", required=False, initial=True)
    lawyer = forms.ModelChoiceField(label="Ответственный юрист", queryset=get_user_model().objects.none(), required=False)

    def __init__(self, *args, contract, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["claim"].queryset = contract.claims.exclude(status=Claim.Status.CANCELLED)
        self.fields["lawyer"].queryset = _lawyers()
        style_fields(self)


class LawsuitCreateView(ClaimsView, FormView):
    template_name = "property/lawsuit_form.html"
    form_class = LawsuitForm
    required_action = "create"

    def get_contract(self):
        if not hasattr(self, "contract"):
            self.contract = get_object_or_404(LeaseContract.objects.select_related("tenant"),
                                              subsystem=self.get_subsystem(), pk=self.kwargs["contract"])
        return self.contract

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "contract": self.get_contract()}

    def get_initial(self):
        claim = self.get_contract().claims.exclude(status=Claim.Status.CANCELLED).order_by("-date").first()
        return {"on_date": timezone.localdate(), "claim": claim, "procedure": Lawsuit.Procedure.CLAIM, "duty_exempt": True,
                "penalty_until_paid": True, "lawyer": self.request.user}

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            suit = pc.create_lawsuit(
                self.get_contract(), on_date=d["on_date"], claim=d["claim"], court_kind=d["court_kind"],
                court_name=d["court_name"], procedure=d["procedure"], other=d["other"] or Decimal(0),
                duty_exempt=d["duty_exempt"], penalty_until_paid=d["penalty_until_paid"], lawyer=d["lawyer"],
                user=self.request.user,
            )
        except ERRORS as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"{suit} подготовлен: цена иска {suit.price} руб., госпошлина {suit.state_duty} руб.")
        return redirect("property-lawsuit-detail", pk=suit.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        contract = self.get_contract()
        on_date = timezone.localdate()
        info = pc.debt_on(contract, on_date)
        kind, name = pc.default_court(contract)
        price = max(info["debt"], Decimal(0)) + max(info["penalty"], Decimal(0))
        ctx.update(page_title=f"Иск по договору {contract.number}", contract=contract, info=info, court=name,
                   duty=pc.state_duty(price, kind), price=price)
        return ctx


class DecisionForm(forms.Form):
    instance = forms.ChoiceField(label="Инстанция", choices=CourtHearing.Instance.choices)
    decided_at = forms.DateField(label="Дата решения", widget=DATE_WIDGET)
    effective_at = forms.DateField(label="Вступило в силу", widget=DATE_WIDGET, required=False)
    result = forms.ChoiceField(label="Итог", choices=Lawsuit.Result.choices)
    awarded_debt = forms.DecimalField(label="Основной долг, руб.", max_digits=18, decimal_places=2, min_value=0)
    awarded_penalty = forms.DecimalField(label="Пени, руб.", max_digits=18, decimal_places=2, min_value=0)
    awarded_costs = forms.DecimalField(label="Судебные расходы, руб.", max_digits=18, decimal_places=2, min_value=0,
                                       required=False)
    duty_to_budget = forms.DecimalField(label="Госпошлина в бюджет, руб.", max_digits=18, decimal_places=2, min_value=0,
                                        required=False)
    penalty_until_paid = forms.BooleanField(label="Пени по день фактической оплаты присуждены", required=False, initial=True)
    note = forms.CharField(label="Резолютивная часть", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class HearingForm(forms.Form):
    starts_at = forms.DateTimeField(label="Дата и время", widget=DATETIME_WIDGET, input_formats=["%Y-%m-%dT%H:%M"])
    instance = forms.ChoiceField(label="Инстанция", choices=CourtHearing.Instance.choices)
    kind = forms.CharField(label="Вид", max_length=128, required=False)
    room = forms.CharField(label="Зал", max_length=32, required=False)
    judge = forms.CharField(label="Судья", max_length=255, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class EnforcementForm(forms.Form):
    writ_number = forms.CharField(label="Исполнительный лист (серия, номер)", max_length=64)
    writ_date = forms.DateField(label="Дата выдачи", widget=DATE_WIDGET)
    amount = forms.DecimalField(label="Сумма по листу, руб.", max_digits=18, decimal_places=2, min_value=Decimal("0.01"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class LawsuitDetailView(ClaimsView, DetailView):
    template_name = "property/lawsuit_detail.html"
    context_object_name = "suit"

    def get_queryset(self):
        return self.lawsuits_qs().select_related("contract", "defendant", "claim", "lawyer", "author", "document")

    def get(self, request, *args, **kwargs):
        suit = self.get_object()
        doc = request.GET.get("doc")
        if doc == "docx":
            return _file(pc.lawsuit_docx(suit), DOCX, f"isk_{suit.number}.docx")
        if doc == "calc":
            return _file(pc.calc_xlsx(suit), XLSX, f"raschet_{suit.number}.xlsx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        suit = self.get_object()
        p = request.POST
        action = p.get("action")
        today = timezone.localdate()
        self.require("delete" if action == "apply" else "change")
        try:
            if action == "file":
                pc.file_lawsuit(suit, filed_at=_parse_date(p.get("day"), today), case_number=p.get("case_number") or "")
                messages.success(request, "Отмечена подача иска.")
            elif action == "accept":
                pc.accept_lawsuit(suit, accepted_at=_parse_date(p.get("day"), today), case_number=p.get("case_number") or "")
                messages.success(request, "Иск принят к производству.")
            elif action == "hearing":
                form = HearingForm(p)
                if not form.is_valid():
                    raise pc.ClaimError("Укажите дату и время заседания")
                pc.add_hearing(suit, user=request.user, **form.cleaned_data)
                messages.success(request, "Заседание добавлено в календарь.")
            elif action == "hearing_result":
                hearing = get_object_or_404(CourtHearing, lawsuit=suit, pk=p.get("hearing"))
                if not (p.get("result") or "").strip():
                    raise pc.ClaimError("Укажите результат заседания")
                next_at = None
                if p.get("next_at"):
                    next_at = timezone.make_aware(datetime.strptime(p["next_at"], "%Y-%m-%dT%H:%M"))  # noqa: DTZ007
                pc.hearing_result(hearing, result=p["result"], next_at=next_at, user=request.user)
                messages.success(request, "Результат заседания записан." + (" Назначено следующее." if next_at else ""))
            elif action == "decision":
                form = DecisionForm(p)
                if not form.is_valid():
                    raise pc.ClaimError("Проверьте реквизиты решения: " + "; ".join(
                        f"{form.fields[f].label}: {e[0]}" for f, e in form.errors.items() if f in form.fields))
                d = form.cleaned_data
                pc.record_decision(suit, decided_at=d["decided_at"], result=d["result"], awarded_debt=d["awarded_debt"],
                                   awarded_penalty=d["awarded_penalty"], awarded_costs=d["awarded_costs"] or Decimal(0),
                                   duty_to_budget=d["duty_to_budget"] or Decimal(0), effective_at=d["effective_at"],
                                   instance=d["instance"], penalty_until_paid=d["penalty_until_paid"], note=d["note"],
                                   user=request.user)
                messages.success(request, "Решение суда внесено. После вступления в силу отразите его в расчётах.")
            elif action == "effective":
                decision = get_object_or_404(CourtDecision, lawsuit=suit, pk=p.get("decision"))
                decision.effective_at = _parse_date(p.get("day"), None)
                if not decision.effective_at:
                    raise pc.ClaimError("Укажите дату вступления в силу")
                decision.save(update_fields=["effective_at"])
                messages.success(request, f"Решение вступило в силу {decision.effective_at:%d.%m.%Y}.")
            elif action == "apply":
                decision = get_object_or_404(CourtDecision, lawsuit=suit, pk=p.get("decision"))
                created = pc.apply_decision(decision, user=request.user)
                messages.success(request, f"Решение отражено в расчётах: операций — {len(created)}.")
            elif action == "enforcement":
                form = EnforcementForm(p)
                if not form.is_valid():
                    raise pc.ClaimError("Укажите реквизиты исполнительного листа")
                pc.add_enforcement(suit, user=request.user, **form.cleaned_data)
                messages.success(request, "Исполнительный лист зарегистрирован.")
            elif action == "enf_step":
                enf = get_object_or_404(Enforcement, lawsuit=suit, pk=p.get("enforcement"))
                pc.enforcement_step(enf, p.get("status") or "", day=_parse_date(p.get("day"), today),
                                    text=p.get("text") or "", fssp_department=p.get("fssp_department") or "",
                                    ip_number=p.get("ip_number") or "", user=request.user)
                messages.success(request, f"Исполнительное производство: {enf.get_status_display().lower()}.")
            elif action == "close":
                result = p.get("result") if p.get("result") in Lawsuit.Result.values else ""
                pc.close_lawsuit(suit, closed_at=_parse_date(p.get("day"), today), result=result)
                messages.success(request, "Дело завершено.")
            elif action == "lawyer":
                suit.lawyer = _lawyers().filter(pk=p.get("lawyer") or 0).first()
                suit.save(update_fields=["lawyer"])
                messages.success(request, "Ответственный юрист назначен.")
        except ERRORS as exc:
            messages.error(request, str(exc))
        return redirect("property-lawsuit-detail", pk=suit.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        suit = self.object
        today = timezone.localdate()
        unpaid, pen = pc._calc_rows(suit.calc)
        enforcements = list(suit.enforcements.prefetch_related("events"))
        for e in enforcements:
            e.collected = pc.enforcement_collected(e)
            e.next_steps = [(s, Enforcement.Status(s).label) for s, (allowed, _, _) in pc.ENFORCEMENT_FLOW.items()
                            if e.status in allowed]
        ctx.update(
            page_title=str(suit), unpaid=unpaid, penalty_rows=pen, today=today, now=timezone.now(),
            hearings=suit.hearings.all(), decisions=suit.decisions.select_related("applied_by"), enforcements=enforcements,
            restructurings=suit.restructurings.all(), balance=pc.debt_on(suit.contract, today),
            hearing_form=HearingForm(initial={"instance": CourtHearing.Instance.FIRST}),
            decision_form=DecisionForm(initial={"decided_at": today, "awarded_debt": suit.debt,
                                                "awarded_penalty": suit.penalty, "result": Lawsuit.Result.WON,
                                                "penalty_until_paid": suit.penalty_until_paid}),
            enforcement_form=EnforcementForm(initial={"amount": suit.price}), results=Lawsuit.Result.choices,
            lawyers=_lawyers(), can_change=self.can("change"), can_apply=self.can("delete"),
            active=suit.status in Lawsuit.ACTIVE,
        )
        return ctx


# --- календарь заседаний -------------------------------------------------------------------

class HearingCalendarView(ClaimsView, TemplateView):
    template_name = "property/hearings.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        try:
            month = date.fromisoformat((self.request.GET.get("month") or "") + "-01")
        except ValueError:
            month = today.replace(day=1)
        end = month.replace(day=monthrange(month.year, month.month)[1])
        qs = (CourtHearing.objects.filter(lawsuit__subsystem=self.get_subsystem(), starts_at__date__range=(month, end))
              .select_related("lawsuit", "lawsuit__defendant", "lawsuit__lawyer"))
        if self.request.GET.get("mine"):
            qs = qs.filter(lawsuit__lawyer=self.request.user)
        days: dict[date, list] = {}
        for h in qs:
            days.setdefault(timezone.localtime(h.starts_at).date(), []).append(h)
        prev_month = (month - timedelta(days=1)).replace(day=1)
        next_month = end + timedelta(days=1)
        ctx.update(page_title="Календарь судебных заседаний", month=month, days=sorted(days.items()), today=today,
                   prev_month=f"{prev_month:%Y-%m}", next_month=f"{next_month:%Y-%m}", mine=self.request.GET.get("mine"),
                   no_result=CourtHearing.objects.filter(lawsuit__subsystem=self.get_subsystem(), result="",
                                                         starts_at__lt=timezone.make_aware(datetime.combine(today, time.min)),
                                                         lawsuit__status__in=Lawsuit.ACTIVE)
                   .select_related("lawsuit")[:20])
        return ctx


# --- реструктуризация и мировые соглашения -------------------------------------------------

class RestructuringForm(forms.Form):
    contract = forms.ModelChoiceField(label="Договор", queryset=LeaseContract.objects.none())
    kind = forms.ChoiceField(label="Вид", choices=Restructuring.Kind.choices)
    number = forms.CharField(label="Номер соглашения", max_length=64)
    signed_at = forms.DateField(label="Дата соглашения", widget=DATE_WIDGET)
    amount = forms.DecimalField(label="Сумма к рассрочке, руб.", max_digits=18, decimal_places=2, min_value=Decimal("0.01"),
                                required=False, help_text="Пусто — весь долг и пени за вычетом отказа")
    months = forms.IntegerField(label="Число ежемесячных платежей", min_value=1, max_value=120)
    first_due = forms.DateField(label="Первый платёж", widget=DATE_WIDGET)
    penalty_waived = forms.DecimalField(label="Отказ от пени, руб.", max_digits=18, decimal_places=2, min_value=0,
                                        required=False)
    pause_penalty = forms.BooleanField(label="Не начислять пени, пока график соблюдается", required=False, initial=True)
    grace_days = forms.IntegerField(label="Допустимая задержка платежа, дней", min_value=0, max_value=60, initial=5)
    lawsuit = forms.ModelChoiceField(label="Иск (для мирового соглашения)", queryset=Lawsuit.objects.none(), required=False)
    note = forms.CharField(label="Условия", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contract"].queryset = (LeaseContract.objects.filter(subsystem=subsystem, status__in=LIVE)
                                            .select_related("tenant").order_by("number"))
        self.fields["contract"].label_from_instance = lambda c: f"{c.number} — {c.tenant.name}"
        self.fields["lawsuit"].queryset = Lawsuit.objects.filter(subsystem=subsystem, status__in=Lawsuit.ACTIVE)
        style_fields(self)

    def clean(self):
        data = super().clean()
        if data.get("kind") == Restructuring.Kind.SETTLEMENT and not data.get("lawsuit"):
            self.add_error("lawsuit", "Мировое соглашение заключается в рамках судебного дела")
        if data.get("lawsuit") and data.get("contract") and data["lawsuit"].contract_id != data["contract"].pk:
            self.add_error("lawsuit", "Иск относится к другому договору")
        return data


class RestructuringListView(ClaimsView, FormView):
    template_name = "property/restructurings.html"
    form_class = RestructuringForm

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "subsystem": self.get_subsystem()}

    def get_initial(self):
        today = timezone.localdate()
        initial = {"signed_at": today, "months": 6, "first_due": (today.replace(day=1) + timedelta(days=32)).replace(day=10),
                   "grace_days": 5, "pause_penalty": True, "kind": Restructuring.Kind.RESTRUCTURING}
        g = self.request.GET
        if g.get("contract", "").isdigit():
            initial["contract"] = int(g["contract"])
        if g.get("lawsuit", "").isdigit():
            initial["lawsuit"] = int(g["lawsuit"])
            initial["kind"] = Restructuring.Kind.SETTLEMENT
        return initial

    def post(self, request, *args, **kwargs):
        self.require("create")
        if request.POST.get("action") == "check":
            n = 0
            for r in Restructuring.objects.filter(subsystem=self.get_subsystem(), status=Restructuring.Status.ACTIVE):
                if pc.check_restructuring(r).status != Restructuring.Status.ACTIVE:
                    n += 1
            messages.success(request, f"Графики проверены; изменили статус: {n}.")
            return redirect(request.path)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        d = form.cleaned_data
        contract = d["contract"]
        waived = d["penalty_waived"] or Decimal(0)
        try:
            amount = d["amount"]
            if not amount:
                info = pc.debt_on(contract, d["signed_at"])
                amount = max(info["debt"], Decimal(0)) + max(info["penalty"], Decimal(0)) - waived
            if amount <= 0:
                raise pc.ClaimError("Нет задолженности для рассрочки")
            r = pc.create_restructuring(
                contract, kind=d["kind"], number=d["number"], signed_at=d["signed_at"],
                items=pc.split_schedule(amount, d["first_due"], d["months"]), penalty_waived=waived,
                pause_penalty=d["pause_penalty"], grace_days=d["grace_days"], lawsuit=d["lawsuit"], note=d["note"],
                user=self.request.user,
            )
        except ERRORS as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"{r} зарегистрировано: {r.items.count()} платежей на {r.amount} руб.")
        return redirect("property-restructuring-detail", pk=r.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        qs = Restructuring.objects.filter(subsystem=self.get_subsystem()).select_related("contract", "contract__tenant",
                                                                                         "lawsuit")
        status = self.request.GET.get("status")
        if status in Restructuring.Status.values:
            qs = qs.filter(status=status)
        ctx.update(page_title="Реструктуризация и мировые соглашения", items=qs[:200], statuses=Restructuring.Status.choices,
                   status=status, can_create=self.can("create"))
        return ctx


class RestructuringDetailView(ClaimsView, DetailView):
    template_name = "property/restructuring_detail.html"
    context_object_name = "r"

    def get_queryset(self):
        return Restructuring.objects.filter(subsystem=self.get_subsystem()).select_related("contract", "contract__tenant",
                                                                                           "lawsuit", "author")

    def post(self, request, *args, **kwargs):
        self.require("change")
        r = self.get_object()
        try:
            if request.POST.get("action") == "check":
                pc.check_restructuring(r)
                messages.info(request, f"График проверен: «{r.get_status_display()}».")
            elif request.POST.get("action") == "cancel":
                pc.cancel_restructuring(r, day=_parse_date(request.POST.get("day"), timezone.localdate()))
                messages.warning(request, "Соглашение расторгнуто, начисление пени возобновлено.")
        except ERRORS as exc:
            messages.error(request, str(exc))
        return redirect("property-restructuring-detail", pk=r.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        r = self.object
        rows = pc.restructuring_progress(r)
        ctx.update(page_title=str(r), rows=rows, paid=sum((row["paid"] for row in rows), Decimal(0)),
                   left=sum((row["left"] for row in rows), Decimal(0)), today=timezone.localdate(),
                   can_change=self.can("change") and r.status == Restructuring.Status.ACTIVE)
        return ctx


# --- сводный отчёт --------------------------------------------------------------------------

class ClaimsReportView(ClaimsView, TemplateView):
    template_name = "property/claims_report.html"

    def get_period(self):
        today = timezone.localdate()
        start = _parse_date(self.request.GET.get("start"), today.replace(month=1, day=1))
        end = _parse_date(self.request.GET.get("end"), today)
        return (start, end) if start <= end else (end, start)

    def get(self, request, *args, **kwargs):
        start, end = self.get_period()
        self.data = pc.summary(self.get_subsystem(), start, end)
        self.load = pc.lawyer_load(self.get_subsystem())
        if request.GET.get("export") == "xlsx":
            return _file(pc.summary_xlsx(self.data, self.load), XLSX, f"pretenzionnaya_rabota_{start:%Y%m%d}_{end:%Y%m%d}.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        query = self.request.GET.copy()
        query["export"] = "xlsx"
        ctx.update(page_title="Претензионно-исковая работа: сводка", data=self.data, load=self.load,
                   export_query=query.urlencode())
        return ctx


def contract_claims_context(contract: LeaseContract) -> dict:
    """Вкладка «Претензии и иски» карточки договора."""
    return {
        "claims_list": contract.claims.select_related("correspondence"),
        "lawsuits_list": contract.lawsuits.select_related("lawyer"),
        "restructurings_list": contract.restructurings.all(),
        "claims_today": timezone.localdate(),
    }

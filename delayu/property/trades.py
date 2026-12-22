"""P14. Приватизация и торги: прогнозные планы, торги, лоты, заявки, итоги, договоры."""

from datetime import date

from django import forms
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_trades import (
    Auction,
    AuctionApplication,
    AuctionLot,
    PrivatizationItem,
    PrivatizationPlan,
)
from delayu.property.casework import (
    CaseworkView,
    ObjectRefField,
    docx_response,
    history,
    search,
    subjects_qs,
    xlsx_response,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.services import property_templates as pt
from delayu.services import property_trades as svc

A, L, App, P, I = Auction, AuctionLot, AuctionApplication, PrivatizationPlan, PrivatizationItem


def _errors(form) -> str:
    return "; ".join(e for errs in form.errors.values() for e in errs)


class TodayForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.DateField) and field.initial is None:
                field.initial = timezone.localdate()
        style_fields(self)


class PlanForm(forms.ModelForm):
    class Meta:
        model = P
        fields = ["year_from", "year_to", "title", "expected_income", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        year = timezone.localdate().year + 1
        self.fields["year_from"].initial, self.fields["year_to"].initial = year, year + 2
        self.fields["title"].initial = f"Прогнозный план (программа) приватизации муниципального имущества на {year}–{year + 2} годы"
        style_fields(self)


class PlanItemForm(TodayForm):
    object = ObjectRefField()
    method = forms.ChoiceField(label="Способ приватизации", choices=I.Method.choices)
    year = forms.IntegerField(label="Год", required=False)
    quarter = forms.IntegerField(label="Квартал", min_value=1, max_value=4, required=False)
    expected_price = forms.DecimalField(label="Ориентировочная цена, руб.", max_digits=18, decimal_places=2, required=False)
    buyer = forms.ModelChoiceField(label="Арендатор (для 159-ФЗ)", queryset=None, required=False)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object"].subsystem = subsystem
        self.fields["buyer"].queryset = subjects_qs(subsystem)


class ApproveForm(TodayForm):
    number = forms.CharField(label="Номер решения Думы", max_length=64)
    day = forms.DateField(label="Дата", widget=DATE_WIDGET)


class OfferForm(TodayForm):
    day = forms.DateField(label="Дата направления", widget=DATE_WIDGET)
    price = forms.DecimalField(label="Цена по оценке, руб.", max_digits=18, decimal_places=2)
    installment_years = forms.IntegerField(label="Рассрочка, лет", min_value=5, max_value=7, required=False)


class AuctionForm(forms.ModelForm):
    class Meta:
        model = A
        fields = ["purpose", "form", "title", "electronic", "platform", "decision", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        from delayu.models_property_casework import PropertyDecision

        self.fields["decision"].queryset = PropertyDecision.objects.filter(subsystem=subsystem).exclude(
            status=PropertyDecision.Status.CANCELLED
        )
        style_fields(self)


class LotForm(TodayForm):
    object = ObjectRefField()
    start_price = forms.DecimalField(label="Начальная цена (годовая плата), руб.", max_digits=18, decimal_places=2, required=False)
    step_percent = forms.DecimalField(label="Шаг, %", max_digits=5, decimal_places=2, initial=5)
    deposit_percent = forms.DecimalField(label="Задаток, %", max_digits=5, decimal_places=2, initial=20)
    cutoff_percent = forms.DecimalField(label="Цена отсечения, %", max_digits=5, decimal_places=2, initial=50)
    lease_years = forms.IntegerField(label="Срок договора, лет", min_value=1, max_value=49, required=False)
    area = forms.DecimalField(label="Площадь, кв. м", max_digits=14, decimal_places=2, required=False)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["object"].subsystem = subsystem


class PublishForm(TodayForm):
    publish_date = forms.DateField(label="Размещение извещения", widget=DATE_WIDGET)
    applications_from = forms.DateField(label="Приём заявок с", widget=DATE_WIDGET)
    applications_to = forms.DateField(label="по", widget=DATE_WIDGET)
    auction_date = forms.DateField(label="Дата торгов", widget=DATE_WIDGET)


class ApplicationForm(TodayForm):
    lot = forms.ModelChoiceField(label="Лот", queryset=None)
    applicant = forms.ModelChoiceField(label="Заявитель", queryset=None)
    day = forms.DateField(label="Дата подачи", widget=DATE_WIDGET)
    deposit_paid_at = forms.DateField(label="Задаток поступил", widget=DATE_WIDGET, required=False)

    def __init__(self, *args, auction, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lot"].queryset = auction.lots.filter(status=L.Status.OPEN)
        self.fields["applicant"].queryset = subjects_qs(auction.subsystem)
        self.fields["deposit_paid_at"].initial = None


class ResultForm(TodayForm):
    winner = forms.ModelChoiceField(label="Победитель", queryset=App.objects.none())
    price = forms.DecimalField(label="Цена, руб.", max_digits=18, decimal_places=2)
    day = forms.DateField(label="Дата протокола", widget=DATE_WIDGET)


class TradesView(CaseworkView):
    module_code = "P14"


# --- Прогнозные планы -----------------------------------------------------------------------------

class PlanListView(TradesView, ListView):
    template_name = "property/privatization_plans.html"
    context_object_name = "plans"
    page_title = "Прогнозные планы приватизации"

    def get_queryset(self):
        from django.db.models import Count, Q, Sum

        return P.objects.filter(subsystem=self.get_subsystem()).annotate(
            n=Count("items"), sold=Count("items", filter=Q(items__status=I.Status.SOLD)),
            income=Sum("items__sale_price", filter=Q(items__status=I.Status.SOLD)),
        )

    def post(self, request, *args, **kwargs):
        self.require("create")
        form = PlanForm(request.POST)
        if not form.is_valid():
            messages.error(request, _errors(form))
            return redirect("property-privatization")
        try:
            plan = svc.create_plan(self.get_subsystem(), user=request.user, **form.cleaned_data)
        except svc.TradeError as exc:
            messages.error(request, str(exc))
            return redirect("property-privatization")
        return redirect("property-privatization-plan", pk=plan.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(form=PlanForm(), can_create=self.can("create"), summary=svc.summary(self.get_subsystem()))
        return ctx


class PlanDetailView(TradesView, TemplateView):
    template_name = "property/privatization_plan.html"

    def get_plan(self):
        return get_object_or_404(P.objects.filter(subsystem=self.get_subsystem()), pk=self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        plan = self.get_plan()
        export = request.GET.get("export")
        if export == "xlsx":
            return xlsx_response(svc.plan_report_xlsx(plan), f"privatizaciya_{plan.year_from}.xlsx")
        if export == "report":
            return docx_response(pt.render(plan.subsystem, "privatization_report", svc.plan_report(plan)),
                                 f"otchet_privatizaciya_{plan.year_from}.docx")
        if export == "offer":
            item = get_object_or_404(plan.items, pk=request.GET.get("item"))
            return docx_response(pt.render(plan.subsystem, "preemptive_offer", svc.offer_context(item)),
                                 f"predlozhenie_{item.pk}.docx")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        plan = self.get_plan()
        action = request.POST.get("action")
        self.require("delete" if action in ("approve", "accept", "sell") else "change")
        item = None
        if request.POST.get("item"):
            item = get_object_or_404(plan.items.select_related("object"), pk=request.POST["item"])
        today = timezone.localdate()
        try:
            if action == "add_item":
                form = PlanItemForm(request.POST, subsystem=plan.subsystem)
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                data = form.cleaned_data
                svc.add_plan_item(plan, obj=data.pop("object"), **data)
                messages.success(request, "Объект включён в план.")
            elif action == "approve":
                form = ApproveForm(request.POST)
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                svc.approve_plan(plan, user=request.user, **form.cleaned_data)
                messages.success(request, "План утверждён, объекты отмечены в реестре.")
            elif action == "exclude":
                svc.exclude_item(item, day=today, reason=request.POST.get("reason", "").strip(), user=request.user)
                messages.success(request, "Объект исключён из плана.")
            elif action == "offer":
                form = OfferForm(request.POST)
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                svc.send_offer(item, user=request.user, **form.cleaned_data)
                messages.success(request, "Предложение арендатору зарегистрировано.")
            elif action == "accept":
                svc.accept_offer(item, day=_day(request), user=request.user)
                messages.success(request, "Предложение принято, объект исключён из реестра.")
            elif action == "lapse":
                svc.offer_lapsed(item, day=_day(request), user=request.user)
                messages.success(request, "Преимущественное право утрачено, объект — на торги.")
        except svc.TradeError as exc:
            messages.error(request, str(exc))
        return redirect("property-privatization-plan", pk=plan.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        plan = self.get_plan()
        ctx.update(
            plan=plan, page_title=str(plan), report=svc.plan_report(plan), events=history(plan),
            items=plan.items.select_related("object", "buyer"),
            item_form=PlanItemForm(subsystem=plan.subsystem), approve_form=ApproveForm(), offer_form=OfferForm(),
            can_change=self.can("change"), can_approve=self.can("delete"), today=timezone.localdate(),
        )
        return ctx


def _day(request) -> date:
    from django.utils.dateparse import parse_date

    return parse_date(request.POST.get("day") or "") or timezone.localdate()


# --- Торги ----------------------------------------------------------------------------------------

class AuctionListView(TradesView, ListView):
    template_name = "property/auction_list.html"
    context_object_name = "auctions"
    paginate_by = 50
    page_title = "Торги"

    def get_queryset(self):
        qs = A.objects.filter(subsystem=self.get_subsystem())
        p = self.request.GET
        if p.get("status") in A.Status.values:
            qs = qs.filter(status=p["status"])
        if p.get("purpose") in A.Purpose.values:
            qs = qs.filter(purpose=p["purpose"])
        return search(qs, p.get("q"), "number", "title", "notice_number", "lots__object__reg_number",
                      "lots__object__cadastral_number").distinct()

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.auctions_xlsx(self.get_queryset()), "torgi.xlsx")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(summary=svc.summary(self.get_subsystem()), filters=self.request.GET, statuses=A.Status.choices,
                   purposes=A.Purpose.choices, query_string=self.query_string(), can_create=self.can("create"))
        return ctx


class AuctionFormView(TradesView, FormView):
    template_name = "property/casework_form.html"
    form_class = AuctionForm

    def dispatch(self, request, *args, **kwargs):
        self.required_action = "change" if "pk" in kwargs else "create"
        return super().dispatch(request, *args, **kwargs)

    def get_auction(self):
        if not hasattr(self, "auction"):
            pk = self.kwargs.get("pk")
            self.auction = get_object_or_404(A.objects.filter(subsystem=self.get_subsystem()), pk=pk) if pk else None
        return self.auction

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        if self.get_auction():
            kwargs["instance"] = self.get_auction()
        return kwargs

    def form_valid(self, form):
        auction = self.get_auction()
        if auction:
            if auction.status != A.Status.DRAFT:
                messages.error(self.request, "После размещения извещения условия не меняются.")
                return redirect("property-auction-detail", pk=auction.pk)
            form.save()
        else:
            try:
                auction = svc.create_auction(self.get_subsystem(), user=self.request.user, **form.cleaned_data)
            except svc.TradeError as exc:
                form.add_error(None, str(exc))
                return self.form_invalid(form)
            messages.success(self.request, f"Зарегистрированы торги {auction.number}.")
        return redirect("property-auction-detail", pk=auction.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        auction = self.get_auction()
        ctx.update(page_title=f"Торги {auction.number}" if auction else "Новые торги",
                   back_url=reverse("property-auction-detail", args=[auction.pk]) if auction else reverse("property-auctions"))
        return ctx


class AuctionDetailView(TradesView, TemplateView):
    template_name = "property/auction_detail.html"
    MANAGER_ACTIONS = {"publish", "review", "result", "fail", "conclude", "cancel"}

    def get_auction(self):
        return get_object_or_404(A.objects.filter(subsystem=self.get_subsystem()).select_related("decision"),
                                 pk=self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        auction = self.get_auction()
        export = request.GET.get("export")
        if export in ("notice", "protocol"):
            return docx_response(pt.render(auction.subsystem, f"auction_{export}", svc.auction_context(auction)),
                                 f"{export}_{auction.pk}.docx")
        if export == "xml" and auction.notice_number:
            response = HttpResponse(svc.notice_xml(auction), content_type="application/xml")
            response["Content-Disposition"] = f'attachment; filename="torgi_{auction.notice_number}.xml"'
            return response
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        auction = self.get_auction()
        action = request.POST.get("action")
        self.require("delete" if action in self.MANAGER_ACTIONS else "change")
        user = request.user
        lot = None
        if request.POST.get("lot_id"):
            lot = get_object_or_404(auction.lots, pk=request.POST["lot_id"])
        try:
            if action == "add_lot":
                form = LotForm(request.POST, subsystem=auction.subsystem)
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                data = form.cleaned_data
                svc.add_lot(auction, obj=data.pop("object"), start_price=data.pop("start_price"), **data)
                messages.success(request, "Лот добавлен.")
            elif action == "remove_lot":
                if auction.status != A.Status.DRAFT:
                    raise svc.TradeError("Лоты снимаются до размещения извещения")
                if lot.plan_item_id:
                    I.objects.filter(pk=lot.plan_item_id, status=I.Status.IN_PROGRESS).update(status=I.Status.PLANNED)
                lot.delete()
                messages.success(request, "Лот удалён.")
            elif action == "publish":
                form = PublishForm(request.POST)
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                svc.publish(auction, user=user, **form.cleaned_data)
                messages.success(request, f"Извещение размещено, № {auction.notice_number}.")
            elif action == "apply":
                form = ApplicationForm(request.POST, auction=auction)
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                data = form.cleaned_data
                svc.register_application(data["lot"], applicant=data["applicant"], day=data["day"],
                                         deposit_paid_at=data["deposit_paid_at"])
                messages.success(request, "Заявка зарегистрирована.")
            elif action == "deposit":
                app = get_object_or_404(App, pk=request.POST.get("app"), lot__auction=auction)
                app.deposit_paid_at = _day(request)
                app.save(update_fields=["deposit_paid_at"])
                messages.success(request, "Поступление задатка отмечено.")
            elif action == "return_deposit":
                app = get_object_or_404(App, pk=request.POST.get("app"), lot__auction=auction)
                svc.return_deposit(app, day=_day(request))
                messages.success(request, "Возврат задатка отмечен.")
            elif action == "review":
                stats = svc.review(auction, day=_day(request), user=user)
                messages.success(request, f"Допущено {stats['admitted']}, отказано {stats['rejected']}.")
            elif action == "result":
                form = ResultForm(request.POST)
                form.fields["winner"].queryset = lot.applications.all()
                if not form.is_valid():
                    raise svc.TradeError(_errors(form))
                svc.record_result(lot, user=user, **form.cleaned_data)
                messages.success(request, f"Итоги по лоту {lot.number} внесены.")
            elif action == "fail":
                svc.fail_lot(lot, day=_day(request), reason=request.POST.get("reason", "").strip(), user=user)
                messages.success(request, f"Лот {lot.number} признан несостоявшимся.")
            elif action == "conclude":
                svc.conclude(lot, day=_day(request), user=user)
                messages.success(request, "Договор оформлен." if lot.contract_id else "Продажа отражена в реестре.")
            elif action == "cancel":
                svc.cancel_auction(auction, day=_day(request), reason=request.POST.get("reason", "").strip(), user=user)
                messages.success(request, "Торги отменены.")
        except svc.TradeError as exc:
            messages.error(request, str(exc))
        return redirect("property-auction-detail", pk=auction.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        auction = self.get_auction()
        lots = list(auction.lots.select_related("object", "contract", "plan_item").prefetch_related("applications__applicant"))
        for lot in lots:
            lot.app_list = list(lot.applications.all())
            lot.admitted = [a for a in lot.app_list if a.status == App.Status.ADMITTED]
        ctx.update(
            auction=auction, page_title=f"Торги {auction.number}", lots=lots, events=history(auction),
            lot_form=LotForm(subsystem=auction.subsystem) if auction.status == A.Status.DRAFT else None,
            publish_form=PublishForm(), application_form=ApplicationForm(auction=auction),
            result_form=ResultForm(), can_change=self.can("change"), can_manage=self.can("delete"),
            today=timezone.localdate(), min_days=svc.NOTICE_DAYS[auction.purpose],
            flow=[(c, label) for c, label in A.Status.choices if c not in (A.Status.FAILED, A.Status.CANCELLED)],
        )
        return ctx

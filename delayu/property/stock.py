"""P21. Складской учёт: склады, номенклатура, документы и остатки."""

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import FormView, ListView, TemplateView

from delayu.models_property_stock import PropertyStockDocument, PropertyStockItem, PropertyWarehouse
from delayu.property.casework import CaseworkView, search, subjects_qs, xlsx_response
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.services import property_stock as svc

W, I, D = PropertyWarehouse, PropertyStockItem, PropertyStockDocument


class WarehouseForm(forms.ModelForm):
    class Meta:
        model = W
        fields = ["code", "name", "kind", "address", "holder"]

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["holder"].queryset = subjects_qs(subsystem).filter(is_balance_holder=True)
        self.fields["holder"].required = False
        self.fields["holder"].help_text = "Нужен для склада балансодержателя. Для склада казны не заполняется."
        style_fields(self)


class ItemForm(forms.ModelForm):
    class Meta:
        model = I
        fields = ["code", "name", "unit", "category"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class DocumentForm(forms.ModelForm):
    class Meta:
        model = D
        fields = ["kind", "date", "warehouse", "warehouse_to", "basis", "note"]
        widgets = {"date": DATE_WIDGET}

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        warehouses = W.objects.filter(subsystem=subsystem, is_active=True)
        self.fields["warehouse"].queryset = warehouses
        self.fields["warehouse_to"].queryset = warehouses
        self.fields["warehouse_to"].required = False
        self.fields["warehouse_to"].help_text = "Только для перемещения."
        self.fields["date"].initial = timezone.localdate()
        style_fields(self)


class LineForm(forms.Form):
    item = forms.ModelChoiceField(queryset=I.objects.none(), label="Номенклатура")
    qty = forms.DecimalField(label="Количество", min_value=0, decimal_places=3, max_digits=14)
    price = forms.DecimalField(label="Цена", min_value=0, decimal_places=2, max_digits=14, initial=0)

    def __init__(self, *args, subsystem, inventory=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = I.objects.filter(subsystem=subsystem, is_active=True)
        if inventory:
            self.fields["qty"].label = "Фактический остаток"
            self.fields["qty"].help_text = "Сколько насчитали. Разница с учётом считается при проведении."
        style_fields(self)


class StockView(CaseworkView):
    module_code = "P21"

    def warehouses(self):
        return W.objects.filter(subsystem=self.get_subsystem())

    def documents(self):
        return D.objects.filter(subsystem=self.get_subsystem())


class StockHomeView(StockView, TemplateView):
    template_name = "property/stock_home.html"
    page_title = "Складской учёт"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        ctx.update(
            summary=svc.summary(subsystem),
            warehouses=self.warehouses().select_related("holder"),
            items=I.objects.filter(subsystem=subsystem),
            documents=self.documents().select_related("warehouse", "warehouse_to")[:8],
            can_create=self.can("create"),
        )
        return ctx


class WarehouseFormView(StockView, FormView):
    template_name = "property/casework_form.html"
    form_class = WarehouseForm
    required_action = "create"
    page_title = "Новый склад"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        return kwargs

    def form_valid(self, form):
        data = form.cleaned_data
        try:
            svc.open_warehouse(
                self.get_subsystem(), code=data["code"], name=data["name"], kind=data["kind"],
                address=data["address"], holder=data["holder"],
            )
        except svc.StockError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, "Склад открыт.")
        return redirect("property-stock")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-stock")
        return ctx


class ItemFormView(StockView, FormView):
    template_name = "property/casework_form.html"
    form_class = ItemForm
    required_action = "create"
    page_title = "Новая номенклатура"

    def form_valid(self, form):
        data = form.cleaned_data
        try:
            svc.open_item(
                self.get_subsystem(), code=data["code"], name=data["name"], unit=data["unit"],
                category=data["category"],
            )
        except svc.StockError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, "Номенклатура добавлена.")
        return redirect("property-stock")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-stock")
        return ctx


class DocumentListView(StockView, ListView):
    template_name = "property/stock_docs.html"
    context_object_name = "documents"
    paginate_by = 50
    page_title = "Складские документы"

    def get_queryset(self):
        qs = self.documents().select_related("warehouse", "warehouse_to")
        params = self.request.GET
        if params.get("kind") in D.Kind.values:
            qs = qs.filter(kind=params["kind"])
        if params.get("status") in D.Status.values:
            qs = qs.filter(status=params["status"])
        warehouse = params.get("warehouse")
        if warehouse and warehouse.isdigit():
            qs = qs.filter(warehouse_id=int(warehouse))
        return search(qs, params.get("q"), "number", "basis", "warehouse__name", "warehouse_to__name")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            filters=self.request.GET, kinds=D.Kind.choices, statuses=D.Status.choices,
            warehouses=self.warehouses(), can_create=self.can("create"), query_string=self.query_string(),
        )
        return ctx


class DocumentFormView(StockView, FormView):
    template_name = "property/casework_form.html"
    form_class = DocumentForm
    required_action = "create"
    page_title = "Новый складской документ"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subsystem"] = self.get_subsystem()
        return kwargs

    def form_valid(self, form):
        data = form.cleaned_data
        try:
            document = svc.draft(
                self.get_subsystem(), kind=data["kind"], day=data["date"], warehouse=data["warehouse"],
                warehouse_to=data["warehouse_to"], basis=data["basis"], note=data["note"], user=self.request.user,
            )
        except svc.StockError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Создан черновик {document.number}.")
        return redirect("property-stock-document", pk=document.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["back_url"] = reverse("property-stock-documents")
        ctx["form_note"] = (
            "Поступление увеличивает остаток. Отпуск, списание и перемещение не проводят склад в минус. "
            "В инвентаризации потом указывается фактический остаток, а не разница."
        )
        return ctx


class DocumentDetailView(StockView, TemplateView):
    template_name = "property/stock_doc.html"

    def get_document(self):
        return get_object_or_404(
            self.documents().select_related("warehouse", "warehouse_to", "created_by", "posted_by"),
            pk=self.kwargs["pk"],
        )

    def post(self, request, *args, **kwargs):
        document = self.get_document()
        action = request.POST.get("action")
        self.require("delete" if action == "delete" else "change")
        try:
            if action == "add_line":
                form = LineForm(request.POST, subsystem=self.get_subsystem(),
                                inventory=document.kind == D.Kind.INVENTORY)
                if not form.is_valid():
                    messages.error(request, "Проверьте количество, цену и номенклатуру.")
                    return redirect("property-stock-document", pk=document.pk)
                svc.add_line(document, form.cleaned_data["item"], form.cleaned_data["qty"], form.cleaned_data["price"])
            elif action == "remove_line":
                line = get_object_or_404(document.lines, pk=request.POST.get("line"))
                svc.remove_line(document, line)
            elif action == "post":
                svc.post(document, user=request.user)
                messages.success(request, f"Документ {document.number} проведён.")
                return redirect("property-stock-document", pk=document.pk)
            elif action == "delete":
                number = document.number
                svc.delete_draft(document)
                messages.success(request, f"Черновик {number} удалён.")
                return redirect("property-stock-documents")
            else:
                messages.error(request, "Неизвестное действие.")
                return redirect("property-stock-document", pk=document.pk)
            messages.success(request, "Сохранено.")
        except svc.StockError as exc:
            messages.error(request, str(exc))
        return redirect("property-stock-document", pk=document.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        document = self.get_document()
        ctx.update(
            document=document, page_title=document.number, lines=document.lines.select_related("item"),
            line_form=LineForm(subsystem=self.get_subsystem(), inventory=document.kind == D.Kind.INVENTORY),
            is_draft=document.status == D.Status.DRAFT, can_change=self.can("change"), can_delete=self.can("delete"),
        )
        return ctx


class BalanceView(StockView, TemplateView):
    template_name = "property/stock_balances.html"
    page_title = "Остатки на складах"

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return xlsx_response(svc.balances_xlsx(self._rows()), "ostatki.xlsx")
        return super().get(request, *args, **kwargs)

    def _rows(self):
        params = self.request.GET
        warehouse_id = int(params["warehouse"]) if params.get("warehouse", "").isdigit() else None
        day = None
        if params.get("day"):
            from django.utils.dateparse import parse_date
            day = parse_date(params["day"])
        return svc.balance_rows(self.get_subsystem(), warehouse_id=warehouse_id, day=day)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        rows = self._rows()
        ctx.update(
            rows=rows, warehouses=self.warehouses(), filters=self.request.GET, query_string=self.query_string(),
            total_amount=sum((row["amount"] for row in rows), start=0),
        )
        return ctx

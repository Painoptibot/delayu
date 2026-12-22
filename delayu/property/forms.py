from django import forms
from django.utils import timezone

from delayu.models_property import (
    PropertyAttachment,
    PropertyBasisDocument,
    PropertyDisposal,
    PropertyEncumbrance,
    PropertyLegalState,
    PropertyLink,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyValue,
)
from delayu.forms import DatePickerInput
from delayu.services.property_form_rules import apply_field_chrome, apply_requisite_checks
from delayu.services.property_registry import (
    CADASTRAL_RE,
    REAL_ESTATE_KINDS,
    kind_attrs,
)

ATTR_FIELD_PREFIX = "attr_"
DATE_WIDGET = DatePickerInput()
DATE_WIDGET.format = "%Y-%m-%d"


def style_fields(form):
    for name, field in form.fields.items():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs.setdefault("class", "form-check-input")
        elif isinstance(widget, forms.Select):
            widget.attrs.setdefault("class", "form-select")
        else:
            widget.attrs.setdefault("class", "form-control")
        if isinstance(widget, forms.DateTimeInput):
            widget.attrs["type"] = "datetime-local"
            widget.format = "%Y-%m-%dT%H:%M"
        elif isinstance(widget, forms.DateInput):
            widget.input_type = "text"
            widget.format = "%Y-%m-%d"
            widget.attrs["type"] = "text"
            widget.attrs["class"] = "form-control delayu-date"
            widget.attrs.setdefault("placeholder", "дд.мм.гггг")
            widget.attrs["autocomplete"] = "off"
        apply_field_chrome(name, widget)
    if not getattr(form, "_property_rules_bound", False):
        original_full_clean = form.full_clean

        def full_clean_with_rules():
            original_full_clean()
            apply_requisite_checks(form)

        form.full_clean = full_clean_with_rules
        form._property_rules_bound = True


class BasisFieldsMixin(forms.Form):
    basis_kind = forms.ChoiceField(
        label="Вид документа-основания", choices=PropertyBasisDocument.Kind.choices, required=False
    )
    basis_number = forms.CharField(label="Номер", max_length=128, required=False)
    basis_date = forms.DateField(label="Дата", required=False, widget=DATE_WIDGET)
    basis_issuer = forms.CharField(label="Кем принят", max_length=255, required=False)
    basis_title = forms.CharField(label="Наименование документа", max_length=512, required=False)

    basis_required = False

    def clean(self):
        data = super().clean()
        if self.basis_required and not (data.get("basis_number") and data.get("basis_date")):
            raise forms.ValidationError("Укажите номер и дату документа-основания.")
        return data

    def basis_field_names(self):
        return ["basis_kind", "basis_number", "basis_date", "basis_issuer", "basis_title"]


class PropertyObjectForm(BasisFieldsMixin, forms.ModelForm):
    effective_date = forms.DateField(
        label="Изменения действуют с", required=False, widget=DATE_WIDGET,
        help_text="Дата в прошлом — исправление истории: изменения распространятся на более поздние сведения.",
    )
    note = forms.CharField(label="Комментарий к изменению", max_length=512, required=False)

    COMMON = ["name", "address", "cadastral_number", "oktmo", "okof", "purpose", "area", "length_m"]
    REGISTRY = ["holder", "parent", "in_treasury", "included_at"]

    class Meta:
        model = PropertyObject
        fields = [
            "name", "address", "cadastral_number", "oktmo", "okof", "purpose", "area", "length_m",
            "holder", "parent", "in_treasury", "included_at",
        ]
        widgets = {"included_at": DATE_WIDGET}

    def __init__(self, *args, subsystem, kind, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.kind = kind
        self.is_create = self.instance.pk is None
        self.fields["holder"].queryset = PropertySubject.objects.filter(subsystem=subsystem, is_active=True)
        parents = PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
        if not self.is_create:
            parents = parents.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = parents
        if kind not in REAL_ESTATE_KINDS:
            for name in ("cadastral_number", "area", "length_m", "oktmo"):
                self.fields.pop(name)
        if self.is_create:
            self.fields.pop("effective_date")
            self.fields.pop("note")
            self.fields["included_at"].initial = timezone.localdate()
        else:
            self.fields.pop("included_at")
            self.fields["effective_date"].required = True
            self.fields["effective_date"].initial = timezone.localdate()
            self.basis_required = False
        current = self.instance.attrs or {}
        for attr in kind_attrs(kind):
            name = ATTR_FIELD_PREFIX + attr.code
            if attr.type == "int":
                field = forms.IntegerField(label=attr.label, required=False)
            elif attr.type == "decimal":
                field = forms.DecimalField(label=attr.label, required=False, decimal_places=4, max_digits=20)
            elif attr.type == "bool":
                field = forms.BooleanField(label=attr.label, required=False)
            elif attr.type == "choice":
                field = forms.ChoiceField(label=attr.label, required=False, choices=(("", "—"), *attr.choices))
            else:
                field = forms.CharField(label=attr.label, required=False, max_length=512)
            field.initial = current.get(attr.code)
            self.fields[name] = field
        style_fields(self)

    def clean_cadastral_number(self):
        value = (self.cleaned_data.get("cadastral_number") or "").strip()
        if value and not CADASTRAL_RE.match(value):
            raise forms.ValidationError("Формат кадастрового номера: 23:43:0000000:123.")
        if value:
            dup = PropertyObject.objects.filter(
                subsystem=self.subsystem, cadastral_number=value, status=PropertyObject.Status.ACTIVE
            )
            if self.instance.pk:
                dup = dup.exclude(pk=self.instance.pk)
            first = dup.first()
            if first:
                raise forms.ValidationError(f"Объект с таким кадастровым номером уже в реестре: {first.reg_number}.")
        return value

    def clean(self):
        data = super().clean()
        effective = data.get("effective_date")
        if effective and self.instance.pk and effective < self.instance.included_at:
            self.add_error("effective_date", "Дата раньше даты включения объекта в реестр.")
        return data

    def _touched(self, name: str) -> bool:
        # При правке «задним числом» форма заполнена текущими значениями: применяем только то, что изменил пользователь.
        return self.is_create or name in self.changed_data

    def attr_values(self) -> dict:
        values = {}
        for attr in kind_attrs(self.kind):
            if not self._touched(ATTR_FIELD_PREFIX + attr.code):
                continue
            value = self.cleaned_data.get(ATTR_FIELD_PREFIX + attr.code)
            if attr.type == "decimal" and value is not None:
                value = format(value.normalize(), "f")
            if attr.type == "bool":
                value = bool(value)
            values[attr.code] = "" if value is None else value
        return values

    def field_values(self) -> dict:
        names = [n for n in self.COMMON + ["holder", "parent", "in_treasury"] if n in self.fields and self._touched(n)]
        return {n: self.cleaned_data.get(n) for n in names}

    def attr_bound_fields(self):
        return [self[ATTR_FIELD_PREFIX + a.code] for a in kind_attrs(self.kind)]

    def common_bound_fields(self):
        return [self[n] for n in self.COMMON if n in self.fields]

    def registry_bound_fields(self):
        return [self[n] for n in self.REGISTRY if n in self.fields]

    def basis_bound_fields(self):
        return [self[n] for n in self.basis_field_names()]


class DisposalForm(BasisFieldsMixin, forms.ModelForm):
    basis_required = True

    class Meta:
        model = PropertyDisposal
        fields = ["kind", "date", "note"]
        widgets = {"date": DATE_WIDGET}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class _ObjectRelatedForm(BasisFieldsMixin, forms.ModelForm):
    def __init__(self, *args, subsystem, obj, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.obj = obj
        subjects = PropertySubject.objects.filter(subsystem=subsystem, is_active=True)
        for name in ("holder", "beneficiary"):
            if name in self.fields:
                self.fields[name].queryset = subjects
        style_fields(self)

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and end <= start:
            self.add_error("date_to", "Дата окончания должна быть позже даты начала.")
        return data


class RightForm(_ObjectRelatedForm):
    class Meta:
        model = PropertyRight
        fields = ["kind", "holder", "share", "date_from", "date_to", "egrn_number", "egrn_date"]
        widgets = {"date_from": DATE_WIDGET, "date_to": DATE_WIDGET, "egrn_date": DATE_WIDGET}

    def clean(self):
        data = super().clean()
        kind, start = data.get("kind"), data.get("date_from")
        exclusive = {PropertyRight.Kind.OPERATIVE, PropertyRight.Kind.ECONOMIC}
        if kind in exclusive and start:
            clash = self.obj.rights.filter(kind__in=exclusive).exclude(date_to__lte=start)
            if clash.exists():
                raise forms.ValidationError(
                    "На объекте уже действует право оперативного управления или хозяйственного ведения. "
                    "Сначала прекратите его."
                )
        return data


class EncumbranceForm(_ObjectRelatedForm):
    class Meta:
        model = PropertyEncumbrance
        fields = ["kind", "beneficiary", "area", "date_from", "date_to", "contract_number", "egrn_number"]
        widgets = {"date_from": DATE_WIDGET, "date_to": DATE_WIDGET}


class LegalStateForm(_ObjectRelatedForm):
    class Meta:
        model = PropertyLegalState
        fields = ["kind", "date_from", "date_to", "note"]
        widgets = {"date_from": DATE_WIDGET, "date_to": DATE_WIDGET}


class ValueForm(_ObjectRelatedForm):
    class Meta:
        model = PropertyValue
        fields = ["kind", "amount", "depreciation", "date"]
        widgets = {"date": DATE_WIDGET}


class LinkForm(forms.ModelForm):
    class Meta:
        model = PropertyLink
        fields = ["kind", "to_object"]

    def __init__(self, *args, subsystem, obj, **kwargs):
        super().__init__(*args, **kwargs)
        self.obj = obj
        self.subsystem = subsystem
        self.fields["to_object"].queryset = PropertyObject.objects.filter(subsystem=subsystem).exclude(pk=obj.pk)
        self.fields["to_object"].label = "Объект"
        style_fields(self)

    def basis_field_names(self):
        return []


class AttachmentForm(forms.Form):
    kind = forms.ChoiceField(label="Вид", choices=PropertyAttachment.Kind.choices)
    title = forms.CharField(label="Наименование", max_length=255, required=False)
    file = forms.FileField(label="Файл")

    def __init__(self, *args, subsystem=None, obj=None, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def basis_field_names(self):
        return []


class TerminateForm(BasisFieldsMixin):
    date_to = forms.DateField(label="Дата прекращения", widget=DATE_WIDGET)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class ExtractForm(forms.Form):
    on_date = forms.DateField(label="Сведения на дату", widget=DATE_WIDGET, initial=timezone.localdate)
    recipient = forms.CharField(label="Кому выдаётся", max_length=512, required=False)
    purpose = forms.CharField(label="Цель запроса", max_length=512, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class SubjectForm(forms.ModelForm):
    confirm_duplicate = forms.BooleanField(label="Сохранить, несмотря на совпадение ИНН/ОГРН", required=False)

    class Meta:
        model = PropertySubject
        fields = [
            "kind", "legal_form", "name", "short_name", "inn", "kpp", "ogrn", "snils", "identity_document",
            "legal_address", "postal_address", "phone", "email", "is_balance_holder", "organization", "is_active",
        ]

    effective_date = forms.DateField(label="Новые реквизиты действуют с", required=False, widget=DATE_WIDGET)
    change_note = forms.CharField(label="Основание изменения реквизитов", max_length=512, required=False)

    def __init__(self, *args, subsystem, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.duplicates = []
        from delayu.models import Organization

        self.fields["organization"].queryset = Organization.objects.filter(subsystem=subsystem, is_active=True)
        self.fields["organization"].help_text = (
            "Сотрудники этой организации видят объекты балансодержателя в кабинете"
        )
        if self.instance.pk:
            self.fields["effective_date"].initial = timezone.localdate()
        else:
            self.fields.pop("effective_date")
            self.fields.pop("change_note")
        style_fields(self)
        import json

        self.party_fill = {
            "short_name": "name.short_with_opf",
            "inn": "inn",
            "kpp": "kpp",
            "ogrn": "ogrn",
            "legal_address": "address.value",
        }
        self.party_fill_json = json.dumps(self.party_fill, ensure_ascii=False)
        self.fields["name"].widget.attrs["data-dadata"] = "party"
        self.fields["name"].widget.attrs["data-dadata-fill"] = self.party_fill_json
        self.fields["name"].widget.attrs["autocomplete"] = "off"

    def clean_inn(self):
        from delayu.services.property_form_rules import digits

        value = digits(self.cleaned_data.get("inn"))
        if value and len(value) not in (10, 12):
            raise forms.ValidationError("ИНН — 10 цифр для организации или 12 для физического лица.")
        return value

    def clean_ogrn(self):
        from delayu.services.property_form_rules import digits

        value = digits(self.cleaned_data.get("ogrn"))
        if value and len(value) not in (13, 15):
            raise forms.ValidationError("ОГРН — 13 цифр, ОГРНИП — 15 цифр.")
        return value

    def clean(self):
        from delayu.services.property_objects import find_subject_duplicates

        data = super().clean()
        if data.get("organization") and not data.get("is_balance_holder"):
            self.add_error("organization", "Доступ в кабинет даётся только балансодержателю.")
        dups = list(
            find_subject_duplicates(
                self.subsystem, inn=data.get("inn", ""), ogrn=data.get("ogrn", ""), exclude_pk=self.instance.pk
            )[:5]
        )
        if dups and not data.get("confirm_duplicate"):
            self.duplicates = dups
            raise forms.ValidationError("Найдены субъекты с тем же ИНН или ОГРН. Проверьте, не дубль ли это.")
        return data

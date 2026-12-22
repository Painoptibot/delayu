from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model

from delayu.forms import BOOTSTRAP, SELECT, BootstrapFormMixin, DatePickerInput
from delayu.widgets_dadata import DadataSnilsInput, DadataTextarea, DadataTextInput
from delayu.widgets_lookup import LookupSelect
from delayu.services.uzhv_nsi import nsi_value_choices
from delayu.models_uzhv import (
    HousingAppeal,
    HousingAppealAttachment,
    HousingCaseAttachment,
    HousingCitizen,
    HousingContract,
    HousingContractAttachment,
    HousingContractConsent,
    HousingCourtCase,
    HousingEnforcementProceeding,
    HousingAdminProtocol,
    HousingHouseholdMember,
    HousingInspection,
    HousingInspectionOrder,
    HousingInspectionPlan,
    HousingInteragencyRequest,
    HousingPrescription,
    HousingQueueCase,
    MunicipalBuilding,
    MunicipalPremise,
    PrivateManagedPremise,
    HousingPersonalAccount,
    HousingPersonalAccountMember,
    HousingOkrugRegisterRow,
)

User = get_user_model()


def _assignee_qs(subsystem):
    return (
        User.objects.filter(
            is_active=True,
            subsystem_memberships__subsystem=subsystem,
        )
        .distinct()
        .order_by("last_name", "first_name", "username")
    )


def user_choice_label(user):
    """Фамилия и имя из таблицы пользователей, логин — чтобы однофамильцев было видно."""
    full = " ".join(part for part in (user.last_name, user.first_name) if part).strip()
    if full:
        return f"{full} ({user.username})"
    return user.username


def _bind_assignee(field, label):
    field.label = label
    field.label_from_instance = user_choice_label
    field.empty_label = "Не назначен"
    field.help_text = "Сотрудник подсистемы из справочника пользователей"


def _bind_lookup(field, kind, placeholder):
    from django.urls import reverse

    field.widget = LookupSelect(
        attrs={
            "class": SELECT + " uzhv-lookup",
            "data-lookup": kind,
            "data-placeholder": placeholder,
            "data-lookup-url": reverse("uzhv-lookup"),
        }
    )
    field.widget.choices = field.choices


def _prepare_appeal_relations(form, subsystem):
    form.fields["citizen"].label = "Гражданин"
    form.fields["housing_case"].label = "Учётное дело"
    form.fields["subject"].label = "Тема"
    form.fields["body"].label = "Содержание"
    form.fields["received_at"].label = "Дата поступления"
    _bind_assignee(form.fields["assignee"], "Исполнитель")
    if subsystem:
        form.fields["citizen"].queryset = HousingCitizen.objects.filter(
            subsystem=subsystem
        ).order_by("last_name", "first_name")
        form.fields["housing_case"].queryset = HousingQueueCase.objects.filter(
            subsystem=subsystem
        ).select_related("citizen")
        form.fields["assignee"].queryset = _assignee_qs(subsystem)
    _bind_lookup(form.fields["citizen"], "citizen", "Фамилия, имя или СНИЛС")
    _bind_lookup(form.fields["housing_case"], "case", "Номер дела или фамилия")


class HousingCitizenForm(BootstrapFormMixin, forms.ModelForm):
    confirm_duplicate = forms.BooleanField(
        required=False,
        label="Это другой человек с той же фамилией и именем",
    )

    def __init__(self, *args, subsystem=None, **kwargs):
        self.subsystem = subsystem
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        last = (cleaned.get("last_name") or "").strip()
        first = (cleaned.get("first_name") or "").strip()
        if not last or not first or cleaned.get("confirm_duplicate"):
            return cleaned
        same = HousingCitizen.objects.filter(last_name__iexact=last, first_name__iexact=first)
        if self.subsystem is not None:
            same = same.filter(subsystem=self.subsystem)
        if self.instance.pk:
            same = same.exclude(pk=self.instance.pk)
        count = same.count()
        if count:
            self.add_error(
                "confirm_duplicate",
                f"Уже есть карточек с такой фамилией и именем: {count}. Отметьте поле выше, если это другой человек.",
            )
        return cleaned

    class Meta:
        model = HousingCitizen
        fields = [
            "last_name",
            "first_name",
            "middle_name",
            "snils",
            "passport_series",
            "passport_number",
            "passport_issued_at",
            "passport_issued_by",
            "birth_date",
            "phone",
            "email",
            "reg_address",
        ]
        widgets = {
            "last_name": DadataTextInput(
                dadata_type="fio",
                dadata_parts="SURNAME",
                dadata_fill={"first_name": "name", "middle_name": "patronymic"},
            ),
            "first_name": DadataTextInput(dadata_type="fio", dadata_parts="NAME"),
            "middle_name": DadataTextInput(dadata_type="fio", dadata_parts="PATRONYMIC"),
            "snils": DadataSnilsInput(),
            "phone": DadataTextInput(dadata_type="phone"),
            "email": DadataTextInput(dadata_type="email"),
            "passport_series": DadataTextInput(
                dadata_type="passport",
                dadata_fill={"passport_number": "number"},
            ),
            "passport_number": DadataTextInput(dadata_type="passport"),
            "passport_issued_by": DadataTextarea(dadata_type="fms_unit", rows=2),
            "reg_address": DadataTextarea(dadata_type="address", rows=2),
            "birth_date": DatePickerInput(),
            "passport_issued_at": DatePickerInput(),
        }


class HousingQueueCaseForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingQueueCase
        fields = [
            "citizen",
            "case_number",
            "category",
            "status",
            "registered_at",
            "assignee",
            "income_verified",
            "low_income_conclusion",
            "household_size",
            "monthly_income",
            "property_value",
            "removed_at",
            "removal_reason",
            "notes",
            "provided_premise",
        ]
        widgets = {
            "registered_at": DatePickerInput(),
            "removed_at": DatePickerInput(),
            "low_income_conclusion": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "category": forms.Select(attrs={"class": SELECT}),
            "status": forms.Select(attrs={"class": SELECT}),
            "removal_reason": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["citizen"].label = "Гражданин"
        self.fields["category"].label = "Категория"
        self.fields["status"].label = "Статус"
        self.fields["notes"].label = "Примечание"
        _bind_assignee(self.fields["assignee"], "Исполнитель по делу")
        if subsystem:
            self.fields["citizen"].queryset = HousingCitizen.objects.filter(
                subsystem=subsystem
            ).order_by("last_name", "first_name")
            self.fields["assignee"].queryset = _assignee_qs(subsystem)
            self.fields["assignee"].required = False
            self.fields["provided_premise"].queryset = MunicipalPremise.objects.filter(
                building__subsystem=subsystem
            ).select_related("building")
        self.fields["provided_premise"].required = False
        _bind_lookup(self.fields["citizen"], "citizen", "Фамилия, имя или СНИЛС")
        _bind_lookup(self.fields["provided_premise"], "premise", "Адрес и номер помещения")


class HousingAppealRegisterForm(BootstrapFormMixin, forms.ModelForm):
    """Регистрация нового обращения (без ответа)."""

    class Meta:
        model = HousingAppeal
        fields = ["citizen", "housing_case", "subject", "body", "received_at", "assignee"]
        widgets = {
            "received_at": DatePickerInput(),
            "body": forms.Textarea(attrs={"rows": 4, "class": BOOTSTRAP}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        _prepare_appeal_relations(self, subsystem)
        for name in ("citizen", "housing_case", "assignee"):
            self.fields[name].required = False


class HousingAppealForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingAppeal
        fields = [
            "citizen",
            "housing_case",
            "subject",
            "body",
            "received_at",
            "assignee",
            "status",
            "conclusion_kind",
            "answer_text",
            "answered_at",
            "building",
            "premise",
            "housing_effect",
        ]
        widgets = {
            "received_at": DatePickerInput(),
            "answered_at": DatePickerInput(),
            "body": forms.Textarea(attrs={"rows": 4, "class": BOOTSTRAP}),
            "answer_text": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "status": forms.Select(attrs={"class": SELECT}),
            "conclusion_kind": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        _prepare_appeal_relations(self, subsystem)
        self.fields["status"].label = "Статус"
        for name in ("citizen", "housing_case", "assignee", "answered_at", "conclusion_kind", "building", "premise", "housing_effect"):
            self.fields[name].required = False
        if subsystem:
            self.fields["building"].queryset = MunicipalBuilding.objects.filter(subsystem=subsystem)
            self.fields["premise"].queryset = MunicipalPremise.objects.filter(building__subsystem=subsystem)
        _bind_lookup(self.fields["building"], "building", "Адрес дома")
        _bind_lookup(self.fields["premise"], "premise", "Адрес и номер помещения")

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        if status in (HousingAppeal.Status.ANSWERED, HousingAppeal.Status.CLOSED):
            if not cleaned.get("answer_text", "").strip():
                self.add_error("answer_text", "Укажите текст ответа")
        return cleaned


class MunicipalBuildingForm(BootstrapFormMixin, forms.ModelForm):
    geocode_from_address = forms.BooleanField(
        label="Определить координаты по адресу при сохранении",
        required=False,
        initial=False,
        help_text="Если широта и долгота не указаны — DaData (при DADATA_API_KEY) или HTTP Геокодер Яндекса (YANDEX_MAPS_API_KEY).",
    )

    class Meta:
        model = MunicipalBuilding
        fields = [
            "address",
            "cadastral_number",
            "floors",
            "year_built",
            "condition",
            "total_area_sqm",
            "residents_count",
            "in_resettlement_program",
            "in_reconstruction_zone",
            "reconstruction_program",
            "reconstruction_since",
            "latitude",
            "longitude",
            "notes",
        ]
        widgets = {
            "address": DadataTextInput(dadata_type="address", dadata_geo=True),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "condition": forms.Select(attrs={"class": SELECT}),
            "reconstruction_program": forms.TextInput(attrs={"class": BOOTSTRAP}),
            "reconstruction_since": DatePickerInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["condition"].label = "Состояние"
        self.fields["notes"].label = "Примечание"

    def clean(self):
        cleaned = super().clean()
        lat = cleaned.get("latitude")
        lng = cleaned.get("longitude")
        address = (cleaned.get("address") or "").strip()
        if address:
            from delayu.services.uzhv_address import parse_house_address

            parsed = parse_house_address(address)
            if parsed.name and parsed.house:
                cleaned["address"] = parsed.display()
                address = cleaned["address"]
            duplicate = MunicipalBuilding.objects.filter(
                subsystem_id=self.instance.subsystem_id,
                address_key=parsed.key,
            ).exclude(pk=self.instance.pk)
            if self.instance.subsystem_id and duplicate.exists():
                self.add_error("address", "Дом с таким адресом уже есть в жилфонде")
        if cleaned.get("geocode_from_address") and address and (lat is None or lng is None):
            from delayu.services.uzhv_map import geocode_address

            lat, lng = geocode_address(address)
            cleaned["latitude"] = lat
            cleaned["longitude"] = lng
        if (lat is None) ^ (lng is None):
            raise forms.ValidationError("Укажите и широту, и долготу, либо оставьте оба поля пустыми.")
        return cleaned


class MunicipalPremiseForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = MunicipalPremise
        fields = [
            "number",
            "area_sqm",
            "rooms",
            "status",
            "unfit_for_living",
            "unfit_decision_ref",
            "unfit_decision_at",
            "unfit_reason",
            "usable_for_purpose",
            "specialized_orphan",
        ]
        widgets = {
            "status": forms.Select(attrs={"class": SELECT}),
            "unfit_decision_at": DatePickerInput(),
            "unfit_reason": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }



class HousingOkrugRegisterForm(BootstrapFormMixin, forms.ModelForm):
    district = forms.ChoiceField(
        label="Округ",
        choices=(
            ("западный", "Западный"),
            ("центральный", "Центральный"),
            ("прикубанский", "Прикубанский"),
            ("карасунский", "Карасунский"),
        ),
        widget=forms.Select(attrs={"class": SELECT}),
    )

    class Meta:
        model = HousingOkrugRegisterRow
        fields = [
            "district",
            "street",
            "house",
            "liter",
            "purpose",
            "flat",
            "area",
            "uk_data",
            "uk_name",
            "residents",
            "resident_count",
            "privat_names",
            "privat_number",
            "privat_date",
            "exclude_info",
            "exclude_extra",
            "rights_info",
            "rights_extra",
            "service_order",
            "emergency",
            "justice_request",
        ]
        widgets = {
            "residents": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "privat_names": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "exclude_info": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "exclude_extra": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "rights_info": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "rights_extra": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "service_order": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }

    def clean_flat(self):
        from delayu.services.uzhv_normalize import normalize_premise_number

        return normalize_premise_number(self.cleaned_data.get("flat") or "")


class HousingCaseAttachmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingCaseAttachment
        fields = ["title", "doc_kind", "file"]
        widgets = {
            "doc_kind": forms.Select(attrs={"class": SELECT}),
        }


class HousingAppealAttachmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingAppealAttachment
        fields = ["title", "doc_kind", "file"]
        widgets = {
            "doc_kind": forms.Select(attrs={"class": SELECT}),
        }


class HousingInspectionPlanForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingInspectionPlan
        fields = [
            "plan_number",
            "title",
            "period_from",
            "period_to",
            "basis",
            "status",
            "approved_at",
            "notes",
        ]
        widgets = {
            "period_from": DatePickerInput(),
            "period_to": DatePickerInput(),
            "approved_at": DatePickerInput(),
            "basis": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "status": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["approved_at"].required = False


class HousingInspectionOrderForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingInspectionOrder
        fields = [
            "order_number",
            "addressee",
            "object_type",
            "building",
            "check_address",
            "check_subject",
            "plan",
            "issued_at",
            "conduct_by",
            "status",
            "notes",
        ]
        widgets = {
            "issued_at": DatePickerInput(),
            "conduct_by": DatePickerInput(),
            "object_type": forms.Select(attrs={"class": SELECT}),
            "addressee": DadataTextInput(dadata_type="party"),
            "check_address": DadataTextarea(dadata_type="address", rows=2),
            "status": forms.Select(attrs={"class": SELECT}),
            "plan": forms.Select(attrs={"class": SELECT}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["building"].queryset = MunicipalBuilding.objects.filter(subsystem=subsystem)
            self.fields["plan"].queryset = HousingInspectionPlan.objects.filter(
                subsystem=subsystem
            ).exclude(status=HousingInspectionPlan.Status.COMPLETED)
            self.fields["building"].required = False
            self.fields["plan"].required = False


class HousingInspectionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingInspection
        fields = [
            "plan",
            "inspection_number",
            "inspection_type",
            "object_type",
            "building",
            "counterparty_name",
            "check_subject",
            "planned_date",
            "completed_date",
            "inspector",
            "status",
            "result_summary",
            "violations_found",
        ]
        widgets = {
            "planned_date": DatePickerInput(),
            "completed_date": DatePickerInput(),
            "counterparty_name": DadataTextInput(dadata_type="party"),
            "result_summary": forms.Textarea(attrs={"rows": 4, "class": BOOTSTRAP}),
            "inspection_type": forms.Select(attrs={"class": SELECT}),
            "object_type": forms.Select(attrs={"class": SELECT}),
            "status": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["building"].queryset = MunicipalBuilding.objects.filter(
                subsystem=subsystem
            )
            self.fields["plan"].queryset = HousingInspectionPlan.objects.filter(
                subsystem=subsystem
            ).exclude(status=HousingInspectionPlan.Status.COMPLETED).order_by("-period_from")
            self.fields["plan"].required = False
            self.fields["inspector"].queryset = _assignee_qs(subsystem)
            self.fields["building"].required = False
            self.fields["inspector"].required = False
            self.fields["completed_date"].required = False
            subjects = nsi_value_choices(subsystem, "uzhv_inspection_subjects")
            if subjects:
                self.fields["check_subject"] = forms.ChoiceField(
                    choices=[("", "— выберите —")] + subjects,
                    required=False,
                    widget=forms.Select(attrs={"class": SELECT}),
                    label="Предмет проверки",
                )


class HousingPrescriptionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingPrescription
        fields = [
            "prescription_number",
            "issued_at",
            "due_date",
            "description",
            "status",
            "fulfilled_at",
        ]
        widgets = {
            "issued_at": DatePickerInput(),
            "due_date": DatePickerInput(),
            "fulfilled_at": DatePickerInput(),
            "description": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "status": forms.Select(attrs={"class": SELECT}),
        }


class HousingCourtCaseForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingCourtCase
        fields = [
            "inspection",
            "prescription",
            "court_name",
            "case_number",
            "check_address",
            "building",
            "premise",
            "housing_effect",
            "defendant_name",
            "next_hearing_date",
            "ufssp_reference",
            "status",
            "notes",
        ]
        widgets = {
            "court_name": DadataTextInput(dadata_type="party"),
            "defendant_name": DadataTextInput(dadata_type="fio"),
            "check_address": DadataTextarea(dadata_type="address", rows=2),
            "next_hearing_date": DatePickerInput(),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "status": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["inspection"].queryset = HousingInspection.objects.filter(
                subsystem=subsystem
            ).order_by("-planned_date")
            self.fields["prescription"].queryset = HousingPrescription.objects.filter(
                inspection__subsystem=subsystem
            ).select_related("inspection")
            self.fields["building"].queryset = MunicipalBuilding.objects.filter(subsystem=subsystem)
            self.fields["premise"].queryset = MunicipalPremise.objects.filter(building__subsystem=subsystem)
            for f in ("inspection", "prescription", "next_hearing_date", "ufssp_reference", "building", "premise", "housing_effect"):
                self.fields[f].required = False
            _bind_lookup(self.fields["building"], "building", "Адрес дома")
            _bind_lookup(self.fields["premise"], "premise", "Адрес и номер помещения")


class HousingEnforcementProceedingForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingEnforcementProceeding
        fields = [
            "court_case",
            "proceeding_number",
            "debtor_name",
            "check_address",
            "court_decision",
            "initiated_at",
            "completed_at",
            "bailiff_office",
            "status",
            "notes",
        ]
        widgets = {
            "initiated_at": DatePickerInput(),
            "completed_at": DatePickerInput(),
            "check_address": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "court_decision": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "status": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["court_case"].queryset = HousingCourtCase.objects.filter(
                subsystem=subsystem
            ).order_by("-next_hearing_date")
            self.fields["completed_at"].required = False


class HousingInteragencyRequestForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingInteragencyRequest
        fields = [
            "request_number",
            "request_type",
            "channel",
            "recipient_name",
            "subject",
            "housing_case",
            "citizen",
            "sent_at",
            "due_date",
            "answered_at",
            "response_summary",
            "status",
        ]
        widgets = {
            "recipient_name": DadataTextInput(dadata_type="party"),
            "sent_at": DatePickerInput(),
            "due_date": DatePickerInput(),
            "answered_at": DatePickerInput(),
            "subject": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "response_summary": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "request_type": forms.Select(attrs={"class": SELECT}),
            "channel": forms.Select(attrs={"class": SELECT}),
            "status": forms.Select(attrs={"class": SELECT}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["housing_case"].queryset = HousingQueueCase.objects.filter(
                subsystem=subsystem
            ).select_related("citizen")
            self.fields["citizen"].queryset = HousingCitizen.objects.filter(
                subsystem=subsystem
            ).order_by("last_name", "first_name")
            _bind_lookup(self.fields["citizen"], "citizen", "Фамилия, имя или СНИЛС")
            _bind_lookup(self.fields["housing_case"], "case", "Номер дела или фамилия")
            for f in ("housing_case", "citizen", "answered_at"):
                self.fields[f].required = False


class HousingAdminProtocolForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingAdminProtocol
        fields = [
            "protocol_number",
            "protocol_date",
            "legal_article",
            "violator_name",
            "fine_amount",
            "status",
            "notes",
        ]
        widgets = {
            "violator_name": DadataTextInput(dadata_type="fio"),
            "protocol_date": DatePickerInput(),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "status": forms.Select(attrs={"class": SELECT}),
        }


class HousingContractForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingContract
        fields = [
            "contract_number",
            "contract_type",
            "type_seq",
            "citizen",
            "premise",
            "basis",
            "basis_details",
            "predecessor",
            "signed_at",
            "valid_until",
            "is_active",
            "terminated_at",
            "termination_reason",
            "incoming_number",
            "mfc_number",
            "received_on",
            "execution_on",
            "application_status",
            "contract_requisites",
            "executor",
            "refusal_reason",
            "service_position",
            "mfc_office_code",
            "subject",
            "notes",
        ]
        widgets = {
            "signed_at": DatePickerInput(),
            "valid_until": DatePickerInput(),
            "terminated_at": DatePickerInput(),
            "received_on": DatePickerInput(),
            "execution_on": DatePickerInput(),
            "contract_type": forms.Select(attrs={"class": SELECT}),
            "basis": forms.Select(attrs={"class": SELECT}),
            "application_status": forms.Select(attrs={"class": SELECT}),
            "predecessor": forms.Select(attrs={"class": SELECT}),
            "executor": forms.Select(attrs={"class": SELECT}),
            "refusal_reason": forms.Select(attrs={"class": SELECT}),
            "service_position": forms.Select(attrs={"class": SELECT}),
            "mfc_office_code": forms.Select(attrs={"class": SELECT}),
            "termination_reason": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "subject": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }
        help_texts = {
            "contract_number": "Порядковый номер в этом году. Вид договора — отдельное поле, суффикс в номер не пишется.",
            "type_seq": "Порядковый номер договоров этого вида. Подставляется сам и его можно поправить.",
            "basis": "Социальный найм: постановление, решение суда или ордер. Остальные виды — только постановление администрации.",
            "basis_details": "Если здесь номер и дата постановления, в карточке откроется файл MPA.",
            "predecessor": "Дети-сироты могут продолжиться социальным наймом, социальный найм — приватизацией. Только то же помещение.",
            "execution_on": "Пустая дата для заявления считается как дата поступления плюс 59 календарных дней.",
            "contract_requisites": "Заполняется, когда результат заявления — договор.",
        }

    def __init__(self, *args, subsystem=None, hide_privatization=False, actor=None, **kwargs):
        from delayu.services.uzhv_contract_desk import ensure_contract_desk_storage

        ensure_contract_desk_storage()
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.hide_privatization = hide_privatization
        self.actor = actor if actor is not None and getattr(actor, "is_authenticated", False) else None
        keep_privatization = (
            self.instance.pk
            and self.instance.contract_type == HousingContract.ContractType.PRIVATIZATION
        )
        specific = [
            choice for choice in HousingContract.ContractType.choices
            if choice[0] != HousingContract.ContractType.SPECIAL
            and not (
                hide_privatization
                and not keep_privatization
                and choice[0] == HousingContract.ContractType.PRIVATIZATION
            )
        ]
        if self.instance.pk and self.instance.contract_type == HousingContract.ContractType.SPECIAL:
            specific = list(HousingContract.ContractType.choices)
        self.fields["contract_type"].choices = specific
        if hide_privatization and not keep_privatization:
            self.fields["contract_type"].help_text = (
                "Приватизацию заводят в разделе «Заявления на приватизацию», не в этом списке."
            )
        self.fields["contract_type"].label = "Вид договора"
        self.fields["type_seq"].label = "Порядковый номер вида"
        self.fields["type_seq"].required = False
        self.fields["type_seq"].widget.attrs["min"] = "1"
        self.fields["type_seq"].widget.attrs["inputmode"] = "numeric"
        if not self.instance.pk:
            from django.urls import reverse

            self.fields["type_seq"].widget.attrs["data-suggest"] = "1"
            self.fields["type_seq"].widget.attrs["data-seq-url"] = reverse("uzhv-contract-type-seq")
        if subsystem and not self.instance.pk and not self.is_bound and not self.initial.get("type_seq"):
            from delayu.services.uzhv import next_type_seq

            kind = self.initial.get("contract_type") or HousingContract.ContractType.SOCIAL
            self.fields["type_seq"].initial = next_type_seq(subsystem, kind)
        self.fields["citizen"].label = "Гражданин"
        self.fields["premise"].label = "Помещение"
        self.fields["is_active"].label = "Действует"
        self.fields["predecessor"].required = False
        self.fields["predecessor"].queryset = HousingContract.objects.none()
        self.fields["basis"].required = False
        self.fields["application_status"].required = False
        self.fields["received_on"].required = False
        self.fields["execution_on"].required = False
        self.fields["executor"].required = False
        self.fields["refusal_reason"].required = False
        self.fields["service_position"].required = False
        self.fields["mfc_office_code"].required = False
        self.review_warning = ""
        if subsystem:
            citizens = HousingCitizen.objects.filter(subsystem=subsystem).order_by("last_name", "first_name")
            premises = MunicipalPremise.objects.filter(
                building__subsystem=subsystem
            ).select_related("building")
            if self.instance.pk:
                if self.instance.citizen_id:
                    citizens = citizens.filter(pk=self.instance.citizen_id)
                building_id = (
                    MunicipalPremise.objects.filter(pk=self.instance.premise_id)
                    .values_list("building_id", flat=True)
                    .first()
                    if self.instance.premise_id
                    else None
                )
                if building_id:
                    premises = premises.filter(building_id=building_id).order_by("number")
            self.fields["citizen"].queryset = citizens
            self.fields["premise"].queryset = premises
            if not self.instance.pk:
                _bind_lookup(self.fields["citizen"], "citizen", "Фамилия, имя или СНИЛС")
                _bind_lookup(self.fields["premise"], "premise", "Адрес и номер помещения")
            self.fields["premise"].required = False
            self.fields["valid_until"].required = False
            self.fields["terminated_at"].required = False
            self.fields["termination_reason"].required = False
            expected = {
                HousingContract.ContractType.SOCIAL: HousingContract.ContractType.ORPHAN,
                HousingContract.ContractType.PRIVATIZATION: HousingContract.ContractType.SOCIAL,
            }.get(self.instance.contract_type)
            if self.instance.premise_id and expected:
                candidates = HousingContract.objects.filter(
                    subsystem=subsystem,
                    premise_id=self.instance.premise_id,
                    contract_type=expected,
                ).exclude(pk=self.instance.pk)
                if self.instance.predecessor_id:
                    candidates = candidates | HousingContract.objects.filter(pk=self.instance.predecessor_id)
                self.fields["predecessor"].queryset = candidates.select_related("citizen")
            from django.contrib.auth import get_user_model

            from delayu.services.uzhv_contract_desk import (
                actor_service_position,
                position_choices,
                refusal_choices,
            )
            from delayu.services.uzhv_mfc_registry import mfc_directory

            staff = (
                get_user_model()
                .objects.filter(subsystem_memberships__subsystem=subsystem, is_active=True)
                .distinct()
                .order_by("last_name", "username")
            )
            if self.actor is not None and not staff.filter(pk=self.actor.pk).exists():
                staff = (staff | get_user_model().objects.filter(pk=self.actor.pk)).distinct()
            self.fields["executor"].queryset = staff
            if not self.instance.pk and self.actor is not None and not self.is_bound:
                self.fields["executor"].initial = self.actor.pk
                self.fields["executor"].widget.attrs["data-autofill"] = str(self.actor.pk)
                from delayu.models_business import UserProfile

                staff_ids = list(staff.values_list("pk", flat=True))
                names = {
                    row.user_id: (row.middle_name or "").strip()
                    for row in UserProfile.objects.filter(user_id__in=staff_ids).only("user_id", "middle_name")
                }

                def executor_label(person, names=names):
                    parts = [
                        (person.last_name or "").strip(),
                        (person.first_name or "").strip(),
                        names.get(person.pk, ""),
                    ]
                    return " ".join(part for part in parts if part) or person.username

                self.fields["executor"].label_from_instance = executor_label
            reasons = list(refusal_choices(subsystem))
            current_reason = (self.instance.refusal_reason or "") if self.instance.pk else ""
            picked = [
                part.strip()
                for part in current_reason.replace(" | ", "\n").split("\n")
                if part.strip()
            ]
            known = {name for name, _label in reasons}
            for part in picked:
                if part not in known:
                    reasons.append((part, part))
            self.fields["refusal_reason"] = forms.MultipleChoiceField(
                label="Причина отказа",
                required=False,
                choices=reasons,
                initial=picked,
                widget=forms.CheckboxSelectMultiple(attrs={"class": "uzhv-refusal-list"}),
            )
            positions = position_choices(subsystem)
            if self.instance.pk:
                current_position = self.instance.service_position or ""
            elif self.is_bound:
                current_position = (self.data.get("service_position") or "").strip()
            elif self.actor is not None:
                current_position = actor_service_position(self.actor, subsystem)
            else:
                current_position = ""
            if current_position and current_position not in positions:
                positions = [current_position, *positions]
            position_attrs = {"class": SELECT}
            if current_position and not self.instance.pk and not self.is_bound:
                position_attrs["data-autofill"] = current_position
            self.fields["service_position"] = forms.ChoiceField(
                label="Должность по служебному найму",
                required=False,
                initial=current_position,
                choices=[("", "—")] + [(name, name) for name in positions],
                widget=forms.Select(attrs=position_attrs),
            )
            offices = mfc_directory(subsystem).values.filter(is_active=True).order_by("code")
            office_pairs = [
                (
                    office.code,
                    office.name if office.name and office.name != office.code else f"МФЦ {office.code}",
                )
                for office in offices
            ]
            current_office = (self.instance.mfc_office_code or "") if self.instance.pk else ""
            if current_office and current_office not in {code for code, _label in office_pairs}:
                office_pairs = [(current_office, f"МФЦ {current_office}"), *office_pairs]
            self.fields["mfc_office_code"] = forms.ChoiceField(
                label="Отделение МФЦ",
                required=False,
                initial=current_office,
                choices=[("", "—")] + office_pairs,
                widget=forms.Select(attrs={"class": SELECT}),
            )

    def clean_refusal_reason(self):
        picked = self.cleaned_data.get("refusal_reason") or []
        if isinstance(picked, str):
            return picked.strip()
        return " | ".join(part.strip() for part in picked if str(part).strip())

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_active") is False and not cleaned.get("termination_reason", "").strip():
            self.add_error("termination_reason", "Укажите основание расторжения")
        ctype = cleaned.get("contract_type")
        if (
            self.hide_privatization
            and ctype == HousingContract.ContractType.PRIVATIZATION
            and not (
                self.instance.pk
                and self.instance.contract_type == HousingContract.ContractType.PRIVATIZATION
            )
        ):
            self.add_error(
                "contract_type",
                "Приватизацию заводят в разделе «Заявления на приватизацию».",
            )
        basis = cleaned.get("basis") or ""
        social_bases = {
            HousingContract.BasisKind.DECREE,
            HousingContract.BasisKind.COURT,
            HousingContract.BasisKind.WARRANT,
        }
        if ctype == HousingContract.ContractType.SOCIAL:
            if not self.instance.pk and not basis:
                self.add_error("basis", "Укажите основание: постановление, решение суда или ордер.")
            elif basis and basis not in social_bases:
                self.add_error("basis", "Для социального найма выберите постановление, решение суда или ордер.")
        elif ctype:
            if basis in {HousingContract.BasisKind.COURT, HousingContract.BasisKind.WARRANT}:
                self.add_error("basis", "Для этого вида основанием служит постановление администрации.")
            elif not basis:
                cleaned["basis"] = HousingContract.BasisKind.DECREE
        if ctype != HousingContract.ContractType.PRIVATIZATION:
            cleaned["application_status"] = ""
        predecessor = cleaned.get("predecessor")
        premise = cleaned.get("premise")
        expected = {
            HousingContract.ContractType.SOCIAL: HousingContract.ContractType.ORPHAN,
            HousingContract.ContractType.PRIVATIZATION: HousingContract.ContractType.SOCIAL,
        }.get(ctype)
        if predecessor:
            if predecessor.contract_type != expected:
                self.add_error(
                    "predecessor",
                    "Социальный найм продолжает договор детей-сирот, приватизация — социальный найм.",
                )
            elif not premise or predecessor.premise_id != premise.pk:
                self.add_error("predecessor", "Связь ставится только по тому же помещению.")
        from delayu.services.uzhv_contract_desk import (
            active_social_on_premise,
            open_applications_on_free_premise,
            open_review_on_premise,
        )
        from delayu.services.uzhv_mfc_registry import office_code

        exclude = self.instance.pk
        premise_changed = not self.instance.pk or self.instance.premise_id != getattr(premise, "pk", None)
        activating = bool(cleaned.get("is_active", True)) and (not self.instance.pk or not self.instance.is_active)
        if premise and ctype == HousingContract.ContractType.SOCIAL and cleaned.get("is_active", True):
            if (premise_changed or activating) and active_social_on_premise(premise.pk, exclude):
                self.add_error("premise", "На это помещение уже есть действующий договор социального найма.")
        if premise and premise_changed and open_applications_on_free_premise(premise, exclude):
            self.add_error("premise", "Свободное помещение уже выбрано в другом заявлении на рассмотрении.")
        if premise and open_review_on_premise(premise.pk, exclude):
            self.review_warning = "По этому адресу уже есть заявление на рассмотрении."
        office = (cleaned.get("mfc_office_code") or "").strip()
        number = cleaned.get("mfc_number") or ""
        if office and number and office_code(number) and office_code(number) != office:
            self.add_error("mfc_number", "Номер МФЦ должен заканчиваться на код выбранного отделения.")
        if ctype == HousingContract.ContractType.SERVICE:
            cleaned["service_position"] = cleaned.get("service_position") or ""
        else:
            cleaned["service_position"] = ""
        if cleaned.get("application_status") != HousingContract.ApplicationStatus.REFUSAL:
            cleaned["refusal_reason"] = ""
        if not cleaned.get("type_seq") and self.subsystem and ctype:
            from delayu.services.uzhv import next_type_seq

            cleaned["type_seq"] = next_type_seq(self.subsystem, ctype)
        return cleaned


class PrivatizationJournalLinksForm(forms.Form):
    """Заявитель и помещение журнала. Список не выгружает весь справочник в страницу."""

    citizen = forms.ModelChoiceField(queryset=HousingCitizen.objects.none(), label="Заявитель")
    premise = forms.ModelChoiceField(
        queryset=MunicipalPremise.objects.none(),
        required=False,
        label="Помещение",
    )

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem is None:
            return
        self.fields["citizen"].queryset = HousingCitizen.objects.filter(subsystem=subsystem)
        self.fields["premise"].queryset = MunicipalPremise.objects.filter(
            building__subsystem=subsystem
        ).select_related("building")
        _bind_lookup(self.fields["citizen"], "citizen", "Фамилия, имя или СНИЛС")
        _bind_lookup(self.fields["premise"], "premise", "Адрес и номер помещения")


class HousingContractConsentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingContractConsent
        fields = [
            "consent_type",
            "decision",
            "subject",
            "document_number",
            "registered_at",
            "notes",
        ]
        widgets = {
            "consent_type": forms.Select(attrs={"class": SELECT}),
            "decision": forms.Select(attrs={"class": SELECT}),
            "registered_at": DatePickerInput(),
            "subject": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }


class HousingContractAttachmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingContractAttachment
        fields = ["title", "doc_kind", "file"]
        widgets = {
            "doc_kind": forms.Select(attrs={"class": SELECT}),
        }


class HousingPersonalAccountForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingPersonalAccount
        fields = [
            "account_number",
            "tenant_citizen",
            "living_area_sqm",
            "total_area_sqm",
            "utility_services",
            "is_active",
            "opened_at",
            "closed_at",
            "notes",
        ]
        widgets = {
            "opened_at": DatePickerInput(),
            "closed_at": DatePickerInput(),
            "utility_services": forms.Textarea(attrs={"rows": 3, "class": BOOTSTRAP}),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["tenant_citizen"].queryset = HousingCitizen.objects.filter(
                subsystem=subsystem
            ).order_by("last_name", "first_name")
            self.fields["tenant_citizen"].required = False
            self.fields["closed_at"].required = False


class HousingPersonalAccountMemberForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingPersonalAccountMember
        fields = [
            "full_name",
            "relation",
            "birth_date",
            "registered_from",
            "registered_to",
            "sort_order",
        ]
        widgets = {
            "relation": forms.Select(attrs={"class": SELECT}),
            "birth_date": DatePickerInput(),
            "registered_from": DatePickerInput(),
            "registered_to": DatePickerInput(),
        }


class PrivateManagedPremiseForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = PrivateManagedPremise
        fields = [
            "address",
            "premise_number",
            "cadastral_number",
            "area_sqm",
            "rooms",
            "owner_name",
            "owner_phone",
            "management_since",
            "notes",
        ]
        widgets = {
            "address": DadataTextarea(dadata_type="address", rows=2),
            "owner_name": DadataTextInput(dadata_type="fio"),
            "owner_phone": DadataTextInput(dadata_type="phone"),
            "management_since": DatePickerInput(),
            "notes": forms.Textarea(attrs={"rows": 2, "class": BOOTSTRAP}),
        }


class HousingHouseholdMemberForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = HousingHouseholdMember
        fields = [
            "full_name",
            "relation",
            "birth_date",
            "snils",
            "passport_series",
            "passport_number",
            "reg_address",
            "monthly_income",
            "sort_order",
        ]
        widgets = {
            "full_name": DadataTextInput(dadata_type="fio"),
            "snils": DadataSnilsInput(),
            "passport_series": DadataTextInput(
                dadata_type="passport",
                dadata_fill={"passport_number": "number"},
            ),
            "passport_number": DadataTextInput(dadata_type="passport"),
            "reg_address": DadataTextarea(dadata_type="address", rows=2),
            "birth_date": DatePickerInput(),
            "relation": forms.Select(attrs={"class": SELECT}),
        }


HousingHouseholdMemberFormSet = forms.inlineformset_factory(
    HousingQueueCase,
    HousingHouseholdMember,
    form=HousingHouseholdMemberForm,
    extra=1,
    can_delete=True,
)

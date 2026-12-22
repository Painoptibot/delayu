from django import forms
from django.contrib.auth import get_user_model

from delayu.forms import BOOTSTRAP, SELECT, BootstrapFormMixin, DatePickerInput
from delayu.models import CaseFile, Correspondence, PrintTemplate

User = get_user_model()


class InboundRegisterForm(BootstrapFormMixin, forms.Form):
    subject = forms.CharField(label="Тема", max_length=500)
    counterparty = forms.CharField(label="Отправитель", max_length=255)
    reg_date = forms.DateField(
        label="Дата регистрации",
        widget=DatePickerInput(),
    )
    assignee = forms.ModelChoiceField(
        label="Исполнитель",
        queryset=User.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": SELECT}),
    )
    case = forms.ModelChoiceField(
        label="Дело",
        queryset=CaseFile.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": SELECT}),
    )
    create_case = forms.BooleanField(
        label="Создать новое дело",
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input", "id": "id_create_case"}),
    )
    new_case_title = forms.CharField(
        label="Название нового дела",
        max_length=500,
        required=False,
        widget=forms.TextInput(
            attrs={"class": BOOTSTRAP, "placeholder": "По умолчанию — тема обращения"}
        ),
    )
    status = forms.ChoiceField(
        label="Статус",
        choices=Correspondence.Status.choices,
        initial=Correspondence.Status.REGISTERED,
        widget=forms.Select(attrs={"class": SELECT}),
    )

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            users = User.objects.filter(subsystem_memberships__subsystem=subsystem).distinct()
            self.fields["assignee"].queryset = users
            self.fields["case"].queryset = CaseFile.objects.filter(
                subsystem=subsystem, is_archived=False
            )
        from delayu.services.nsi_choices import apply_field

        apply_field(
            self, "status", subsystem, "correspondence_status", Correspondence.Status.choices
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("create_case") and cleaned.get("case"):
            self.add_error("case", "Выберите существующее дело или отметьте создание нового.")
        if cleaned.get("create_case") and not cleaned.get("new_case_title"):
            cleaned["new_case_title"] = cleaned.get("subject", "")
        return cleaned


class OutboundRegisterForm(InboundRegisterForm):
    linked_incoming = forms.ModelChoiceField(
        label="В ответ на входящее",
        queryset=Correspondence.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": SELECT}),
    )

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, subsystem=subsystem, **kwargs)
        self.fields.pop("create_case", None)
        self.fields.pop("new_case_title", None)
        if subsystem:
            self.fields["linked_incoming"].queryset = Correspondence.objects.filter(
                subsystem=subsystem, direction=Correspondence.Direction.IN
            ).order_by("-reg_date")


class CorrespondenceRouteForm(BootstrapFormMixin, forms.Form):
    to_user = forms.ModelChoiceField(
        label="Кому",
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": SELECT}),
    )
    comment = forms.CharField(
        label="Резолюция / комментарий",
        required=False,
        widget=forms.Textarea(attrs={"class": BOOTSTRAP, "rows": 2}),
    )

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["to_user"].queryset = User.objects.filter(
                subsystem_memberships__subsystem=subsystem
            ).distinct()


class PrintTemplateForm(BootstrapFormMixin, forms.ModelForm):
    remove_file = forms.BooleanField(
        label="Убрать загруженный файл и собирать документ из текста",
        required=False,
    )

    class Meta:
        model = PrintTemplate
        fields = ["code", "name", "body", "output_format", "template_file", "is_active"]
        labels = {
            "code": "Код",
            "name": "Название",
            "body": "Текст шаблона",
            "output_format": "Формат готового файла",
            "template_file": "Файл шаблона Word",
            "is_active": "Действует",
        }
        widgets = {
            "body": forms.Textarea(attrs={"class": BOOTSTRAP, "rows": 14}),
            "output_format": forms.Select(attrs={"class": SELECT}),
            "template_file": forms.ClearableFileInput(attrs={"class": BOOTSTRAP, "accept": ".docx"}),
        }
        help_texts = {
            "body": "Подстановки пишутся в двойных фигурных скобках. Пустая строка — новый абзац.",
            "output_format": "В этом формате файл скачивается из дела, отчёта и выгрузки, если на кнопке не выбран другой.",
            "template_file": "Скачайте файл, поправьте его в Word и загрузите обратно. Метки в двойных фигурных скобках сохраняются.",
        }

    def __init__(self, *args, subsystem=None, **kwargs):
        self.subsystem = subsystem
        super().__init__(*args, **kwargs)

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip()
        if self.subsystem:
            taken = PrintTemplate.objects.filter(subsystem=self.subsystem, code=code)
            if self.instance.pk:
                taken = taken.exclude(pk=self.instance.pk)
            if taken.exists():
                raise forms.ValidationError("Шаблон с таким кодом уже есть.")
        return code

    def clean_template_file(self):
        upload = self.cleaned_data.get("template_file")
        if not upload or getattr(upload, "name", "") == getattr(self.instance, "template_file", None).name:
            return upload
        name = (getattr(upload, "name", "") or "").lower()
        if name and not name.endswith(".docx"):
            raise forms.ValidationError("Файл шаблона нужен в формате Word (.docx).")
        return upload

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self.cleaned_data.get("remove_file") and not self.files.get("template_file"):
            if obj.template_file:
                obj.template_file.delete(save=False)
            obj.template_file = ""
        if commit:
            obj.save()
        return obj


class ScanBatchForm(BootstrapFormMixin, forms.Form):
    case = forms.ModelChoiceField(
        label="Дело",
        queryset=CaseFile.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": SELECT}),
    )
    correspondence = forms.ModelChoiceField(
        label="Корреспонденция",
        queryset=Correspondence.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": SELECT}),
    )
    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        if subsystem:
            self.fields["case"].queryset = CaseFile.objects.filter(
                subsystem=subsystem, is_archived=False
            )
            self.fields["correspondence"].queryset = Correspondence.objects.filter(
                subsystem=subsystem
            ).order_by("-reg_date")[:100]

"""Общее для экранов модулей P13–P20: базовый класс, поле объекта реестра по номеру, выгрузки."""

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import FileResponse, HttpResponse

from delayu.models_property import PropertyObject, PropertySubject
from delayu.property.registry import PropertyView
from delayu.services import property_casework as cw

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class CaseworkView(PropertyView):
    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied

    def query_string(self) -> str:
        query = self.request.GET.copy()
        query.pop("page", None)
        return query.urlencode()


def xlsx_response(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def docx_response(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=DOCX)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def document_response(document) -> FileResponse:
    return FileResponse(document.file.open("rb"), as_attachment=True, filename=document.file.name.rsplit("/", 1)[-1])


def find_object(subsystem, value: str):
    value = (value or "").strip()
    if not value:
        return None
    qs = PropertyObject.objects.filter(subsystem=subsystem)
    return qs.filter(reg_number=value).first() or qs.filter(cadastral_number=value).order_by("status", "pk").first()


class ObjectRefField(forms.CharField):
    """Объект реестра по реестровому или кадастровому номеру — без выпадающего списка на 210 тыс. строк."""

    def __init__(self, *args, subsystem=None, **kwargs):
        kwargs.setdefault("label", "Объект (реестровый или кадастровый номер)")
        kwargs.setdefault("max_length", 64)
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem

    def clean(self, value):
        value = super().clean(value)
        if not value:
            return None
        obj = find_object(self.subsystem, value)
        if obj is None:
            raise forms.ValidationError(f"Объект «{value}» не найден в реестре.")
        return obj


def subjects_qs(subsystem):
    return PropertySubject.objects.filter(subsystem=subsystem, is_active=True).order_by("name")


def staff_qs(subsystem):
    return get_user_model().objects.filter(subsystem_memberships__subsystem=subsystem).distinct().order_by("last_name")


def search(qs, q: str, *fields):
    q = (q or "").strip()
    if not q:
        return qs
    cond = Q()
    for f in fields:
        cond |= Q(**{f"{f}__icontains": q})
    return qs.filter(cond)


def history(obj):
    return cw.history(obj)

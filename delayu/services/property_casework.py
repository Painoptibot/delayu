"""Общие операции дел модулей P13–P20: номера, журнал хода, формирование документов Word."""

from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from delayu.models import DocumentFile, SubsystemMembership
from delayu.models_property import PropertyCounter
from delayu.models_property_casework import PropertyCaseLog
from delayu.services import property_templates


class CaseError(ValueError):
    pass


def next_number(subsystem, key: str, prefix: str, year: int, width: int = 4) -> str:
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(subsystem=subsystem, key=f"{key}:{year}")
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"{prefix}-{year}-{counter.value:0{width}d}"


def author_or_admin(subsystem, user):
    """Автор документа; для регламентных и фоновых операций без пользователя — администратор контура."""
    if getattr(user, "is_authenticated", False):
        return user
    membership = (SubsystemMembership.objects.filter(subsystem=subsystem, role__is_subsystem_admin=True)
                  .select_related("user").order_by("pk").first())
    return membership.user if membership else get_user_model().objects.filter(is_superuser=True).order_by("pk").first()


def entity_of(obj) -> str:
    return obj._meta.model_name


def log(obj, title: str, *, user=None, day: date | None = None, note: str = "", document=None) -> PropertyCaseLog:
    return PropertyCaseLog.objects.create(
        subsystem=obj.subsystem, entity=entity_of(obj), entity_id=obj.pk, date=day or timezone.localdate(),
        title=title[:255], note=note, document=document, author=user if getattr(user, "is_authenticated", False) else None,
    )


def history(obj):
    return PropertyCaseLog.objects.filter(entity=entity_of(obj), entity_id=obj.pk).select_related("author", "document")


def make_document(obj, code: str, context: dict, *, title: str, user=None, file_name: str = "",
                  doc_type=DocumentFile.DocType.OUTGOING) -> DocumentFile:
    """Формирует Word по шаблону контура, сохраняет в документы подсистемы и пишет событие в журнал дела."""
    content = property_templates.render(obj.subsystem, code, context)
    document = DocumentFile(subsystem=obj.subsystem, title=title[:255], doc_type=doc_type,
                            uploaded_by=author_or_admin(obj.subsystem, user))
    document.file.save(file_name or f"{code}_{obj.pk}.docx", ContentFile(content), save=False)
    document.save()
    log(obj, f"Сформирован документ: {title}", user=user, document=document)
    return document

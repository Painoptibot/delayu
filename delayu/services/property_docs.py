"""Документы контура (P07): реестр, версии файлов, согласование по маршруту, регистрация, поручения, исполнение."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from delayu.models import (
    BPMTemplate,
    Correspondence,
    DocumentApprovalStep,
    DocumentFile,
    LeaseContract,
    Notification,
    PropertyDocument,
    TaskItem,
)

ROUTE_PREFIX = "property-doc"
DEFAULT_DUE_DAYS = 10
MAX_FILE_SIZE = 50 * 1024 * 1024

FILE_TYPES = {
    PropertyDocument.Direction.OUT: DocumentFile.DocType.OUTGOING,
    PropertyDocument.Direction.IN: DocumentFile.DocType.INCOMING,
    PropertyDocument.Direction.INTERNAL: DocumentFile.DocType.INTERNAL,
}
EDITABLE = (PropertyDocument.Status.DRAFT, PropertyDocument.Status.REJECTED)


class DocError(ValueError):
    pass


def _notify(user, subsystem, title: str, doc: PropertyDocument, body: str = "", level: str = "info") -> None:
    if user is None:
        return
    Notification.objects.create(user=user, subsystem=subsystem, title=title[:255], body=body[:2000],
                                link=f"/property/documents/{doc.pk}/", level=level)


def store_file(subsystem, user, *, title: str, name: str, content: bytes, doc_type: str,
               previous: DocumentFile | None = None) -> DocumentFile:
    if len(content) > MAX_FILE_SIZE:
        raise DocError("Файл больше 50 МБ")
    f = DocumentFile(subsystem=subsystem, title=title[:255], doc_type=doc_type, uploaded_by=user,
                     content_sha256=hashlib.sha256(content).hexdigest())
    if previous is not None:
        root = previous.get_root()
        f.root_document = root
        f.version = (root.version_siblings().first().version if root else previous.version) + 1
    f.file.save(name, ContentFile(content), save=False)
    f.save()
    if previous is not None:
        DocumentFile.objects.filter(Q(pk=f.root_document_id) | Q(root_document_id=f.root_document_id)).exclude(pk=f.pk).update(
            is_current=False)
    return f


@transaction.atomic
def create_document(subsystem, user, *, direction: str, category: str, title: str, summary: str = "", counterparty: str = "",
                    subject=None, property_object=None, contract: LeaseContract | None = None, claim=None, lawsuit=None,
                    file_name: str = "", content: bytes | None = None, file: DocumentFile | None = None,
                    ext_number: str = "", ext_date: date | None = None, assignee=None, due_date: date | None = None,
                    route: BPMTemplate | None = None) -> PropertyDocument:
    if not title.strip():
        raise DocError("Укажите заголовок документа")
    if contract is not None and subject is None:
        subject = contract.tenant
    if contract is not None and property_object is None:
        item = contract.items.select_related("object").first()
        property_object = item.object if item else None
    doc = PropertyDocument(
        subsystem=subsystem, direction=direction, category=category, title=title.strip()[:500], summary=summary,
        counterparty=(counterparty or (subject.name if subject else ""))[:500], subject=subject,
        property_object=property_object, contract=contract, claim=claim, lawsuit=lawsuit, ext_number=ext_number[:64],
        ext_date=ext_date, author=user, assignee=assignee, due_date=due_date, route=route,
    )
    if file is not None:
        doc.file = file
    elif content is not None:
        doc.file = store_file(subsystem, user, title=title, name=file_name or "document.bin", content=content,
                              doc_type=FILE_TYPES[direction])
    doc.save()
    return doc


def replace_file(doc: PropertyDocument, user, name: str, content: bytes) -> DocumentFile:
    if doc.status not in EDITABLE:
        raise DocError("Файл можно заменить только у проекта или документа, возвращённого на доработку")
    doc.file = store_file(doc.subsystem, user, title=doc.title, name=name, content=content,
                          doc_type=FILE_TYPES[doc.direction], previous=doc.file)
    doc.save(update_fields=["file"])
    return doc.file


def routes(subsystem):
    return BPMTemplate.objects.filter(subsystem=subsystem, is_active=True, code__startswith=ROUTE_PREFIX).order_by("name")


def _route_steps(route: BPMTemplate) -> list[tuple[str, object]]:
    User = get_user_model()
    steps = []
    for i, s in enumerate(route.steps or [], start=1):
        user = User.objects.filter(pk=s.get("assignee_id"), is_active=True).first()
        if user is None:
            raise DocError(f"В маршруте «{route.name}» на этапе {i} не указан действующий согласующий")
        steps.append((s.get("name") or f"Этап {i}", user))
    if not steps:
        raise DocError(f"Маршрут «{route.name}» не содержит этапов")
    return steps


@transaction.atomic
def start_approval(doc: PropertyDocument, user, *, route: BPMTemplate | None = None,
                   approvers: list | None = None) -> list[DocumentApprovalStep]:
    if doc.status not in EDITABLE:
        raise DocError("На согласование направляется проект или документ, возвращённый на доработку")
    if doc.direction == PropertyDocument.Direction.IN:
        raise DocError("Входящие документы не согласуются, их направляют на исполнение")
    if not doc.file_id:
        raise DocError("Приложите файл документа")
    route = route or doc.route
    if approvers:
        steps = [(f"Согласование {i}", u) for i, u in enumerate(approvers, start=1)]
    elif route is not None:
        steps = _route_steps(route)
    else:
        raise DocError("Выберите маршрут согласования или согласующих")
    doc.approval_steps.all().delete()
    now = timezone.now()
    created = [DocumentApprovalStep.objects.create(
        document=doc, order=i, name=name[:255], approver=approver,
        status=DocumentApprovalStep.Status.PENDING if i == 1 else DocumentApprovalStep.Status.WAITING,
        assigned_at=now if i == 1 else None,
    ) for i, (name, approver) in enumerate(steps, start=1)]
    doc.route = route
    doc.status = PropertyDocument.Status.APPROVAL
    doc.save(update_fields=["route", "status"])
    _notify(created[0].approver, doc.subsystem, f"Согласование: {doc.title}", doc, f"Этап «{created[0].name}»")
    return created


def current_step(doc: PropertyDocument) -> DocumentApprovalStep | None:
    return doc.approval_steps.filter(status=DocumentApprovalStep.Status.PENDING).select_related("approver").first()


@transaction.atomic
def decide(doc: PropertyDocument, user, *, approved: bool, comment: str = "") -> DocumentApprovalStep:
    step = current_step(doc)
    if step is None or doc.status != PropertyDocument.Status.APPROVAL:
        raise DocError("Документ не находится на согласовании")
    if step.approver_id != user.pk:
        raise DocError(f"Документ на согласовании у {step.approver}")
    if not approved and not comment.strip():
        raise DocError("Укажите причину возврата на доработку")
    step.status = DocumentApprovalStep.Status.APPROVED if approved else DocumentApprovalStep.Status.REJECTED
    step.comment = comment.strip()
    step.decided_at = timezone.now()
    step.save(update_fields=["status", "comment", "decided_at"])
    if not approved:
        doc.approval_steps.filter(status=DocumentApprovalStep.Status.WAITING).update(status=DocumentApprovalStep.Status.SKIPPED)
        doc.status = PropertyDocument.Status.REJECTED
        doc.save(update_fields=["status"])
        _notify(doc.author, doc.subsystem, f"Возвращён на доработку: {doc.title}", doc, step.comment, level="warning")
        return step
    nxt = doc.approval_steps.filter(status=DocumentApprovalStep.Status.WAITING).order_by("order").first()
    if nxt is None:
        doc.status = PropertyDocument.Status.APPROVED
        doc.save(update_fields=["status"])
        _notify(doc.author, doc.subsystem, f"Согласован: {doc.title}", doc)
    else:
        nxt.status = DocumentApprovalStep.Status.PENDING
        nxt.assigned_at = timezone.now()
        nxt.save(update_fields=["status", "assigned_at"])
        _notify(nxt.approver, doc.subsystem, f"Согласование: {doc.title}", doc, f"Этап «{nxt.name}»")
    return step


@transaction.atomic
def register(doc: PropertyDocument, user, *, reg_date: date | None = None) -> PropertyDocument:
    from delayu.services.correspondence import register_correspondence

    if doc.correspondence_id:
        raise DocError(f"Документ уже зарегистрирован под № {doc.reg_number}")
    if doc.status in (PropertyDocument.Status.APPROVAL, PropertyDocument.Status.REJECTED, PropertyDocument.Status.CANCELLED):
        raise DocError("Регистрируется согласованный документ или проект без маршрута согласования")
    if doc.status == PropertyDocument.Status.DRAFT and doc.approval_steps.exists():
        raise DocError("Документ не прошёл согласование")
    direction = Correspondence.Direction.IN if doc.direction == PropertyDocument.Direction.IN else Correspondence.Direction.OUT
    doc.correspondence = register_correspondence(
        subsystem=doc.subsystem, user=user, direction=direction, subject=doc.title[:255],
        counterparty=doc.counterparty[:255], assignee=doc.assignee, reg_date=reg_date,
    )
    doc.status = PropertyDocument.Status.REGISTERED
    doc.save(update_fields=["correspondence", "status"])
    return doc


def _task_title(doc: PropertyDocument) -> str:
    num = f"вх. № {doc.reg_number}" if doc.reg_number else "входящий"
    return f"Исполнить {num}: {doc.title}"[:255]


@transaction.atomic
def assign(doc: PropertyDocument, user, *, assignee, due_date: date | None = None, comment: str = "") -> TaskItem:
    """Поручение исполнителю: задача в Канбане, отметка в регистрационной карточке, уведомление."""
    from delayu.services.correspondence import route_correspondence

    if doc.direction != PropertyDocument.Direction.IN:
        raise DocError("На исполнение направляются входящие документы")
    if doc.status not in PropertyDocument.OPEN_IN:
        raise DocError("Документ не зарегистрирован или уже исполнен")
    if assignee is None:
        raise DocError("Укажите исполнителя")
    due_date = due_date or doc.due_date or timezone.localdate() + timedelta(days=DEFAULT_DUE_DAYS)
    description = "\n".join(x for x in (doc.summary, comment, f"Карточка: /property/documents/{doc.pk}/") if x)
    if doc.task_id:
        task = doc.task
        task.assignee, task.due_date, task.description = assignee, due_date, description
        task.save(update_fields=["assignee", "due_date", "description"])
    else:
        task = TaskItem.objects.create(subsystem=doc.subsystem, title=_task_title(doc), description=description,
                                       assignee=assignee, due_date=due_date, start_date=timezone.localdate(),
                                       kanban_column=TaskItem.KanbanColumn.TODO, priority=3)
    doc.assignee, doc.due_date, doc.task = assignee, due_date, task
    doc.status = PropertyDocument.Status.IN_WORK
    doc.save(update_fields=["assignee", "due_date", "task", "status"])
    if doc.correspondence_id:
        route_correspondence(doc.correspondence, user, assignee, comment)
    _notify(assignee, doc.subsystem, f"Поручение: {doc.title}", doc, f"Срок исполнения {due_date:%d.%m.%Y}")
    return task


@transaction.atomic
def execute(doc: PropertyDocument, user, *, note: str) -> PropertyDocument:
    if doc.direction != PropertyDocument.Direction.IN or doc.status not in PropertyDocument.OPEN_IN:
        raise DocError("Отметка об исполнении ставится по входящему документу на исполнении")
    if not note.strip():
        raise DocError("Укажите, как исполнен документ")
    doc.status = PropertyDocument.Status.EXECUTED
    doc.executed_at = timezone.now()
    doc.execution_note = note.strip()
    doc.save(update_fields=["status", "executed_at", "execution_note"])
    if doc.task_id:
        TaskItem.objects.filter(pk=doc.task_id).update(status="done", kanban_column=TaskItem.KanbanColumn.DONE,
                                                       completed_at=doc.executed_at)
    if doc.correspondence_id:
        Correspondence.objects.filter(pk=doc.correspondence_id).update(status=Correspondence.Status.CLOSED)
    if doc.sed_status:
        from delayu.services.property_sed import queue_execution_report

        queue_execution_report(doc, user)
    return doc


def cancel(doc: PropertyDocument, user, *, reason: str) -> PropertyDocument:
    if doc.status in (PropertyDocument.Status.SENT, PropertyDocument.Status.EXECUTED, PropertyDocument.Status.CANCELLED):
        raise DocError("Отправленный или исполненный документ не аннулируется")
    if not reason.strip():
        raise DocError("Укажите причину аннулирования")
    doc.status = PropertyDocument.Status.CANCELLED
    doc.execution_note = f"Аннулирован: {reason.strip()}"
    doc.save(update_fields=["status", "execution_note"])
    doc.approval_steps.filter(status__in=(DocumentApprovalStep.Status.PENDING, DocumentApprovalStep.Status.WAITING)).update(
        status=DocumentApprovalStep.Status.SKIPPED)
    if doc.task_id:
        TaskItem.objects.filter(pk=doc.task_id).update(status="cancelled", kanban_column=TaskItem.KanbanColumn.DONE)
    return doc


def from_claim(claim, user) -> PropertyDocument | None:
    """Исходящая претензия в реестре документов: файл и регистрационная карточка — от претензии."""
    if user is None or claim.document_id is None:
        return None
    doc = create_document(claim.subsystem, user, direction=PropertyDocument.Direction.OUT,
                          category=PropertyDocument.Category.CLAIM, title=f"Претензия № {claim.number} по договору {claim.contract.number}",
                          summary=f"Требование об оплате {claim.total} руб. в срок до {claim.due_date:%d.%m.%Y}",
                          contract=claim.contract, claim=claim, file=claim.document)
    if claim.correspondence_id:
        doc.correspondence = claim.correspondence
        doc.status = PropertyDocument.Status.REGISTERED
        doc.save(update_fields=["correspondence", "status"])
    return doc


def backfill(subsystem, user) -> int:
    """Претензии и выписки, сформированные до подключения реестра документов."""
    from delayu.models import Claim, PropertyExtract

    n = 0
    for claim in Claim.objects.filter(subsystem=subsystem, document__isnull=False, documents__isnull=True).select_related("contract"):
        doc = from_claim(claim, claim.author or user)
        if doc and claim.status in ("sent", "delivered", "answered", "paid", "partial", "expired", "lawsuit"):
            PropertyDocument.objects.filter(pk=doc.pk, status=PropertyDocument.Status.REGISTERED).update(status=PropertyDocument.Status.SENT)
        elif doc and claim.status == "cancelled":
            PropertyDocument.objects.filter(pk=doc.pk).update(status=PropertyDocument.Status.CANCELLED)
        n += doc is not None
    linked = set(PropertyDocument.objects.filter(subsystem=subsystem, category=PropertyDocument.Category.EXTRACT)
                 .values_list("file_id", flat=True))
    for ex in PropertyExtract.objects.filter(subsystem=subsystem, document__isnull=False).exclude(document_id__in=linked):
        items = list(ex.items.all()[:2])
        create_document(subsystem, ex.author or user, direction=PropertyDocument.Direction.OUT,
                        category=PropertyDocument.Category.EXTRACT, title=f"Выписка из реестра муниципального имущества № {ex.number}",
                        summary=f"Сведения на {ex.on_date:%d.%m.%Y}", counterparty=ex.recipient,
                        property_object=items[0] if len(items) == 1 else None, file=ex.document)
        n += 1
    return n


def documents_qs(subsystem, params=None):
    params = params or {}
    qs = PropertyDocument.objects.filter(subsystem=subsystem).select_related(
        "correspondence", "contract", "property_object", "subject", "assignee", "file")
    for key in ("direction", "category", "status", "sed_status"):
        if params.get(key):
            qs = qs.filter(**{key: params[key]})
    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(counterparty__icontains=q) | Q(correspondence__reg_number__icontains=q)
                       | Q(ext_number__icontains=q) | Q(sed_number__icontains=q) | Q(contract__number__icontains=q))
    if params.get("contract"):
        qs = qs.filter(contract_id=params["contract"])
    if params.get("object"):
        qs = qs.filter(property_object_id=params["object"])
    return qs

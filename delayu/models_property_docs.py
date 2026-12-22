"""Документы контура (P07): реестр входящих и исходящих, согласование, обмен с СЭД, электронные подписи."""

import uuid

from django.conf import settings
from django.db import models

__all__ = [
    "DocumentApprovalStep",
    "DocumentSignature",
    "PropertyDocument",
]


class PropertyDocument(models.Model):
    class Direction(models.TextChoices):
        OUT = "out", "Исходящий"
        IN = "in", "Входящий"
        INTERNAL = "internal", "Внутренний"

    class Category(models.TextChoices):
        CONTRACT = "contract", "Договор"
        AGREEMENT = "agreement", "Дополнительное соглашение"
        CLAIM = "claim", "Претензия"
        LAWSUIT = "lawsuit", "Исковое заявление"
        NOTICE = "notice", "Уведомление"
        EXTRACT = "extract", "Выписка из реестра"
        LETTER = "letter", "Письмо"
        APPLICATION = "application", "Заявление"
        REQUEST = "request", "Запрос"
        APPEAL = "appeal", "Обращение гражданина"
        ORDER = "order", "Распорядительный акт"
        OTHER = "other", "Прочее"

    class Status(models.TextChoices):
        DRAFT = "draft", "Проект"
        APPROVAL = "approval", "На согласовании"
        APPROVED = "approved", "Согласован"
        REJECTED = "rejected", "Возвращён на доработку"
        REGISTERED = "registered", "Зарегистрирован"
        SENT = "sent", "Отправлен"
        IN_WORK = "in_work", "На исполнении"
        EXECUTED = "executed", "Исполнен"
        CANCELLED = "cancelled", "Аннулирован"

    class SedStatus(models.TextChoices):
        NONE = "", "Не передавался"
        QUEUED = "queued", "В очереди"
        SENT = "sent", "Передан в СЭД"
        DELIVERED = "delivered", "Квитанция получена"
        REGISTERED = "registered", "Зарегистрирован в СЭД"
        REFUSED = "refused", "Отказано в регистрации"
        ERROR = "error", "Ошибка передачи"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_documents")
    direction = models.CharField("Направление", max_length=8, choices=Direction.choices, default=Direction.OUT)
    category = models.CharField("Вид документа", max_length=16, choices=Category.choices, default=Category.LETTER)
    title = models.CharField("Заголовок", max_length=500)
    summary = models.TextField("Краткое содержание", blank=True)
    counterparty = models.CharField("Корреспондент", max_length=500, blank=True)
    subject = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents",
                                verbose_name="Правообладатель / контрагент")
    property_object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="documents", verbose_name="Объект")
    contract = models.ForeignKey("LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents",
                                 verbose_name="Договор")
    claim = models.ForeignKey("Claim", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    lawsuit = models.ForeignKey("Lawsuit", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    file = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             verbose_name="Файл")
    attachments = models.ManyToManyField("DocumentFile", blank=True, related_name="+", verbose_name="Приложения")
    correspondence = models.ForeignKey("Correspondence", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                       verbose_name="Регистрационная карточка")
    ext_number = models.CharField("Номер у отправителя", max_length=64, blank=True)
    ext_date = models.DateField("Дата у отправителя", null=True, blank=True)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.DRAFT)
    route = models.ForeignKey("BPMTemplate", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                              verbose_name="Маршрут согласования")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Исполнитель")
    due_date = models.DateField("Срок исполнения", null=True, blank=True)
    task = models.ForeignKey("TaskItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    executed_at = models.DateTimeField("Исполнен", null=True, blank=True)
    execution_note = models.TextField("Отметка об исполнении", blank=True)
    sed_uid = models.UUIDField("Идентификатор в обмене", default=uuid.uuid4, editable=False)
    sed_status = models.CharField("Статус в СЭД", max_length=12, choices=SedStatus.choices, default=SedStatus.NONE, blank=True)
    sed_number = models.CharField("Номер в СЭД", max_length=64, blank=True)
    sed_date = models.DateField("Дата регистрации в СЭД", null=True, blank=True)
    sed_note = models.CharField("Сообщение СЭД", max_length=500, blank=True)
    sed_updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    OPEN_IN = ("registered", "in_work")

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Документ контура"
        verbose_name_plural = "Документы контура"
        constraints = [models.UniqueConstraint(fields=["sed_uid"], name="property_document_sed_uid_uniq")]
        indexes = [
            models.Index(fields=["subsystem", "direction", "status"]),
            models.Index(fields=["subsystem", "sed_status"]),
        ]

    def __str__(self):
        num = self.reg_number
        return f"{self.get_category_display()} {('№ ' + num) if num else '(проект)'}: {self.title[:80]}"

    @property
    def reg_number(self) -> str:
        return self.correspondence.reg_number if self.correspondence_id else ""

    @property
    def reg_date(self):
        return self.correspondence.reg_date if self.correspondence_id else None


class DocumentApprovalStep(models.Model):
    class Status(models.TextChoices):
        WAITING = "waiting", "Ожидает очереди"
        PENDING = "pending", "На согласовании"
        APPROVED = "approved", "Согласовано"
        REJECTED = "rejected", "Отклонено"
        SKIPPED = "skipped", "Не требуется"

    document = models.ForeignKey(PropertyDocument, on_delete=models.CASCADE, related_name="approval_steps")
    order = models.PositiveSmallIntegerField("Порядок")
    name = models.CharField("Этап", max_length=255)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", verbose_name="Согласующий")
    status = models.CharField("Статус", max_length=10, choices=Status.choices, default=Status.WAITING)
    comment = models.TextField("Комментарий", blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["document", "order", "pk"]
        verbose_name = "Этап согласования документа"
        verbose_name_plural = "Этапы согласования документов"


def _signature_upload(instance, filename):
    code = instance.document.subsystem.code if instance.document_id else "common"
    return f"contour/{code}/signatures/{filename}"


class DocumentSignature(models.Model):
    class Status(models.TextChoices):
        VALID = "valid", "Подпись верна"
        INVALID = "invalid", "Подпись неверна"
        UNVERIFIED = "unverified", "Не проверена"

    document = models.ForeignKey(PropertyDocument, on_delete=models.CASCADE, related_name="signatures")
    file = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             verbose_name="Подписанный файл")
    signature = models.FileField("Файл подписи", upload_to=_signature_upload)
    format = models.CharField("Формат", max_length=16, default="CAdES-BES")
    content_sha256 = models.CharField("SHA-256 подписанного файла", max_length=64, blank=True)
    signer_name = models.CharField("Владелец сертификата", max_length=255, blank=True)
    signer_title = models.CharField("Должность", max_length=255, blank=True)
    signer_org = models.CharField("Организация", max_length=500, blank=True)
    signer_inn = models.CharField("ИНН", max_length=12, blank=True)
    signer_ogrn = models.CharField("ОГРН", max_length=15, blank=True)
    signer_snils = models.CharField("СНИЛС", max_length=14, blank=True)
    cert_serial = models.CharField("Серийный номер сертификата", max_length=80, blank=True)
    cert_issuer = models.CharField("Издатель", max_length=500, blank=True)
    cert_valid_from = models.DateTimeField("Сертификат действует с", null=True, blank=True)
    cert_valid_to = models.DateTimeField("Сертификат действует по", null=True, blank=True)
    algorithm = models.CharField("Алгоритм", max_length=64, blank=True)
    signing_time = models.DateTimeField("Время подписания", null=True, blank=True)
    status = models.CharField("Результат проверки", max_length=12, choices=Status.choices, default=Status.UNVERIFIED)
    backend = models.CharField("Средство проверки", max_length=32, blank=True)
    message = models.TextField("Протокол проверки", blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["document", "-created_at"]
        verbose_name = "Электронная подпись документа"
        verbose_name_plural = "Электронные подписи документов"

    def __str__(self):
        return f"ЭП {self.signer_name or '—'} ({self.get_status_display()})"

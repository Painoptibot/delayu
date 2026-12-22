"""Кабинет балансодержателя (P08): заявки на изменение реестра."""

from django.conf import settings
from django.db import models

__all__ = ["HolderRequest"]


class HolderRequest(models.Model):
    class Kind(models.TextChoices):
        NEW = "new", "Включение нового объекта"
        CHANGE = "change", "Изменение характеристик"
        VALUE = "value", "Изменение стоимости"
        DISPOSAL = "disposal", "Выбытие объекта"

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "На рассмотрении"
        ACCEPTED = "accepted", "Принята"
        REJECTED = "rejected", "Отклонена"
        WITHDRAWN = "withdrawn", "Отозвана"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="holder_requests")
    number = models.CharField("Номер заявки", max_length=32)
    kind = models.CharField("Вид заявки", max_length=16, choices=Kind.choices)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.SUBMITTED)
    holder = models.ForeignKey(
        "PropertySubject", on_delete=models.PROTECT, related_name="holder_requests", verbose_name="Балансодержатель"
    )
    object = models.ForeignKey(
        "PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="holder_requests",
        verbose_name="Объект",
    )
    object_kind = models.CharField("Вид нового объекта", max_length=16, blank=True)
    right_kind = models.CharField("Вид права балансодержателя", max_length=16, blank=True)
    changes = models.JSONField("Изменения (стало)", default=dict, blank=True)
    baseline = models.JSONField("Сведения реестра на дату подачи (было)", default=dict, blank=True)
    effective_date = models.DateField("Изменения действуют с")
    basis_kind = models.CharField("Вид документа-основания", max_length=16, blank=True)
    basis_number = models.CharField("Номер документа-основания", max_length=128, blank=True)
    basis_date = models.DateField("Дата документа-основания", null=True, blank=True)
    basis_title = models.CharField("Наименование документа-основания", max_length=512, blank=True)
    comment = models.TextField("Пояснение балансодержателя", blank=True)
    files = models.ManyToManyField("DocumentFile", blank=True, related_name="+", verbose_name="Файлы")
    source_file = models.ForeignKey(
        "DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Загруженная таблица XLSX",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Подал"
    )
    created_at = models.DateTimeField("Подана", auto_now_add=True)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Рассмотрел",
    )
    reviewed_at = models.DateTimeField("Рассмотрена", null=True, blank=True)
    review_comment = models.TextField("Решение департамента", blank=True)
    basis = models.ForeignKey(
        "PropertyBasisDocument", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Документ-основание в реестре",
    )
    result_object = models.ForeignKey(
        "PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Включённый объект",
    )

    class Meta:
        verbose_name = "Заявка балансодержателя"
        verbose_name_plural = "Заявки балансодержателей"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "number"], name="holder_request_number_uniq"),
        ]
        indexes = [
            models.Index(fields=["subsystem", "status"]),
            models.Index(fields=["holder", "status"]),
        ]

    def __str__(self):
        return f"Заявка № {self.number}"

    @property
    def is_open(self) -> bool:
        return self.status == self.Status.SUBMITTED

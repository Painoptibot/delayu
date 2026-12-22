"""Отчёты и формы (P09) и шаблоны форм (P12): выборки, рассылки, версии шаблонов."""

from django.conf import settings
from django.db import models

__all__ = [
    "PrintTemplateRevision",
    "PropertyQuery",
    "PropertyReportRun",
    "PropertyReportSubscription",
]


class PropertyQuery(models.Model):
    """Сохранённая выборка конструктора: сущность, поля, отборы, группировка."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_queries")
    name = models.CharField("Наименование", max_length=255)
    entity = models.CharField("Сущность", max_length=32)
    spec = models.JSONField("Параметры выборки", default=dict)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+",
                              verbose_name="Автор")
    organization = models.ForeignKey("Organization", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                     verbose_name="Отдел (организация)")
    shared = models.BooleanField("Доступна отделу", default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Выборка"
        verbose_name_plural = "Выборки"
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class PropertyReportSubscription(models.Model):
    """Регламентный отчёт: форма каталога или выборка по расписанию с рассылкой."""

    class Frequency(models.TextChoices):
        DAILY = "daily", "Ежедневно"
        WEEKLY = "weekly", "Еженедельно"
        MONTHLY = "monthly", "Ежемесячно"

    class Format(models.TextChoices):
        XLSX = "xlsx", "Excel (XLSX)"
        CSV = "csv", "CSV"
        ODS = "ods", "OpenDocument (ODS)"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_report_subscriptions")
    name = models.CharField("Наименование", max_length=255)
    report_code = models.CharField("Форма", max_length=64, blank=True)
    query = models.ForeignKey(PropertyQuery, null=True, blank=True, on_delete=models.CASCADE, related_name="subscriptions",
                              verbose_name="Выборка")
    params = models.JSONField("Параметры формы", default=dict, blank=True)
    fmt = models.CharField("Формат файла", max_length=8, choices=Format.choices, default=Format.XLSX)
    frequency = models.CharField("Периодичность", max_length=8, choices=Frequency.choices, default=Frequency.MONTHLY)
    run_hour = models.PositiveSmallIntegerField("Час формирования", default=7)
    weekday = models.PositiveSmallIntegerField("День недели (1 — понедельник)", null=True, blank=True)
    month_day = models.PositiveSmallIntegerField("Число месяца", null=True, blank=True)
    recipients = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="+", verbose_name="Получатели")
    emails = models.TextField("Дополнительные адреса e-mail", blank=True)
    is_active = models.BooleanField("Действует", default=True)
    next_run_at = models.DateTimeField("Следующее формирование", null=True, blank=True)
    last_run_at = models.DateTimeField("Последнее формирование", null=True, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+",
                              verbose_name="Автор")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Регламентный отчёт"
        verbose_name_plural = "Регламентные отчёты"
        ordering = ["name", "pk"]
        indexes = [models.Index(fields=["subsystem", "is_active", "next_run_at"])]

    def __str__(self):
        return self.name


class PropertyReportRun(models.Model):
    """Сформированный по расписанию (или вручную) файл отчёта."""

    class Status(models.TextChoices):
        OK = "ok", "Сформирован"
        ERROR = "error", "Ошибка"

    subscription = models.ForeignKey(PropertyReportSubscription, on_delete=models.CASCADE, related_name="runs")
    status = models.CharField("Статус", max_length=8, choices=Status.choices, default=Status.OK)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    rows = models.PositiveIntegerField("Строк", default=0)
    message = models.TextField("Сообщение", blank=True)
    delivery = models.JSONField("Доставка", default=dict, blank=True)
    created_at = models.DateTimeField("Сформирован", auto_now_add=True)

    class Meta:
        verbose_name = "Формирование отчёта"
        verbose_name_plural = "Журнал формирования отчётов"
        ordering = ["-created_at", "-pk"]


class PrintTemplateRevision(models.Model):
    """Прежняя редакция шаблона печатной формы — для возврата."""

    template = models.ForeignKey("PrintTemplate", on_delete=models.CASCADE, related_name="property_revisions")
    file = models.FileField("Файл шаблона", upload_to="print_templates/revisions/")
    note = models.CharField("Комментарий", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Редакция шаблона"
        verbose_name_plural = "Редакции шаблонов"
        ordering = ["-created_at", "-pk"]

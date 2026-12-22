"""Платежи и расчёты (P05) контура «АИС Имущество»."""

from django.conf import settings
from django.db import models
from django.utils import timezone

__all__ = [
    "Payment",
    "PaymentAllocation",
    "PaymentClarification",
    "PaymentImport",
    "PaymentRefund",
    "PeriodClosing",
    "PropertySettings",
    "SettlementBalance",
]


class PropertySettings(models.Model):
    """Реквизиты получателя платежей и порядок погашения — одна запись на подсистему."""

    class AllocationOrder(models.TextChoices):
        PRINCIPAL_FIRST = "principal_first", "Сначала основной долг, затем пени (ст. 319 ГК РФ)"
        PENALTY_FIRST = "penalty_first", "Сначала пени, затем основной долг"

    subsystem = models.OneToOneField("Subsystem", on_delete=models.CASCADE, related_name="property_settings")
    payee_name = models.CharField("Получатель", max_length=512, blank=True)
    payee_inn = models.CharField("ИНН получателя", max_length=12, blank=True)
    payee_kpp = models.CharField("КПП получателя", max_length=9, blank=True)
    treasury_account = models.CharField("Казначейский счёт", max_length=20, blank=True)
    corr_account = models.CharField("Единый казначейский счёт (ЕКС)", max_length=20, blank=True)
    bik = models.CharField("БИК", max_length=9, blank=True)
    bank_name = models.CharField("Банк получателя", max_length=512, blank=True)
    default_oktmo = models.CharField("ОКТМО по умолчанию", max_length=11, blank=True)
    allocation_order = models.CharField(
        "Порядок погашения", max_length=16, choices=AllocationOrder.choices, default=AllocationOrder.PRINCIPAL_FIRST
    )

    class Meta:
        verbose_name = "Настройки расчётов"
        verbose_name_plural = "Настройки расчётов"

    def __str__(self):
        return f"Настройки расчётов: {self.subsystem}"


class PaymentImport(models.Model):
    class Format(models.TextChoices):
        CLIENT_BANK = "client_bank", "Обмен с клиент-банком (1CClientBankExchange)"
        TABLE = "table", "Таблица XLSX / CSV"
        MANUAL = "manual", "Ручной ввод"
        GISGMP = "gisgmp", "ГИС ГМП"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_payment_imports")
    file_format = models.CharField("Формат", max_length=16, choices=Format.choices)
    file_name = models.CharField("Файл", max_length=255, blank=True)
    file_hash = models.CharField("Контрольная сумма", max_length=64, blank=True)
    period_from = models.DateField("Период с", null=True, blank=True)
    period_to = models.DateField("Период по", null=True, blank=True)
    total = models.PositiveIntegerField("Платежей в файле", default=0)
    created = models.PositiveIntegerField("Загружено", default=0)
    duplicates = models.PositiveIntegerField("Повторы", default=0)
    allocated = models.PositiveIntegerField("Разнесено автоматически", default=0)
    amount = models.DecimalField("Сумма загруженных", max_digits=18, decimal_places=2, default=0)
    protocol = models.TextField("Протокол", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Загрузка выписки"
        verbose_name_plural = "Загрузки выписок"
        constraints = [
            models.UniqueConstraint(
                fields=["subsystem", "file_hash"], condition=~models.Q(file_hash=""), name="property_payment_import_hash_uniq"
            )
        ]

    def __str__(self):
        return f"{self.file_name or self.get_file_format_display()} от {timezone.localtime(self.created_at):%d.%m.%Y}"


class Payment(models.Model):
    class Status(models.TextChoices):
        UNALLOCATED = "unallocated", "Не разнесён"
        PARTIAL = "partial", "Разнесён частично"
        ALLOCATED = "allocated", "Разнесён"
        REFUNDED = "refunded", "Возвращён"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_payments")
    source = models.ForeignKey(PaymentImport, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments")
    date = models.DateField("Дата поступления")
    amount = models.DecimalField("Сумма, руб.", max_digits=18, decimal_places=2)
    doc_number = models.CharField("Номер платёжного документа", max_length=32, blank=True)
    doc_date = models.DateField("Дата платёжного документа", null=True, blank=True)
    payer_name = models.CharField("Плательщик", max_length=512, blank=True)
    payer_inn = models.CharField("ИНН плательщика", max_length=12, blank=True, db_index=True)
    payer_kpp = models.CharField("КПП плательщика", max_length=9, blank=True)
    kbk = models.CharField("КБК", max_length=20, blank=True)
    oktmo = models.CharField("ОКТМО", max_length=11, blank=True)
    uin = models.CharField("УИН", max_length=25, blank=True, db_index=True)
    purpose = models.TextField("Назначение платежа", blank=True)
    fingerprint = models.CharField(max_length=64, editable=False)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.UNALLOCATED)
    contract = models.ForeignKey(
        "LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="payments",
        verbose_name="Договор",
    )
    match_rule = models.CharField("Правило сопоставления", max_length=255, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "Платёж"
        verbose_name_plural = "Платежи"
        constraints = [models.UniqueConstraint(fields=["subsystem", "fingerprint"], name="property_payment_fingerprint_uniq")]
        indexes = [models.Index(fields=["subsystem", "status", "date"])]

    def __str__(self):
        number = f"№ {self.doc_number} " if self.doc_number else ""
        return f"П/п {number}от {self.date:%d.%m.%Y} на {self.amount} руб."


class PaymentAllocation(models.Model):
    class Kind(models.TextChoices):
        DEBT = "debt", "Основной долг"
        PENALTY = "penalty", "Пени"

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="allocations")
    contract = models.ForeignKey("LeaseContract", on_delete=models.PROTECT, related_name="allocations")
    obligation = models.ForeignKey("FinancialObligation", on_delete=models.PROTECT, related_name="allocations")
    kind = models.CharField("Вид", max_length=8, choices=Kind.choices, default=Kind.DEBT)
    amount = models.DecimalField("Сумма, руб.", max_digits=18, decimal_places=2)
    posted_on = models.DateField("Дата учёта")
    auto = models.BooleanField("Автоматически", default=False)
    rule = models.CharField("Правило", max_length=255, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField("Отменена", null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cancel_reason = models.CharField("Причина отмены", max_length=512, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = "Разноска платежа"
        verbose_name_plural = "Разноски платежей"
        indexes = [models.Index(fields=["obligation", "kind"]), models.Index(fields=["contract", "posted_on"])]


class PaymentClarification(models.Model):
    """Уточнение вида и принадлежности платежа."""

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="clarifications")
    number = models.CharField("Номер", max_length=32)
    date = models.DateField("Дата")
    old_values = models.JSONField("Было", default=dict)
    new_values = models.JSONField("Стало", default=dict)
    reason = models.CharField("Основание", max_length=512)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Уточнение платежа"
        verbose_name_plural = "Уточнения платежей"


class PaymentRefund(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Заявка"
        APPROVED = "approved", "Согласована"
        PAID = "paid", "Возвращено"
        REJECTED = "rejected", "Отклонена"

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="refunds")
    number = models.CharField("Номер заявки", max_length=32)
    date = models.DateField("Дата заявки")
    amount = models.DecimalField("Сумма, руб.", max_digits=18, decimal_places=2)
    reason = models.CharField("Основание", max_length=512)
    recipient = models.TextField("Реквизиты получателя", blank=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    paid_at = models.DateField("Дата возврата", null=True, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Возврат платежа"
        verbose_name_plural = "Возвраты платежей"


class PeriodClosing(models.Model):
    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_closings")
    closed_to = models.DateField("Период закрыт по")
    note = models.CharField("Комментарий", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-closed_to"]
        verbose_name = "Закрытие периода"
        verbose_name_plural = "Закрытия периодов"
        constraints = [models.UniqueConstraint(fields=["subsystem", "closed_to"], name="property_closing_uniq")]

    def __str__(self):
        return f"Закрыто по {self.closed_to:%d.%m.%Y}"


class SettlementBalance(models.Model):
    """Сальдо по договору и КБК, зафиксированное при закрытии периода."""

    closing = models.ForeignKey(PeriodClosing, on_delete=models.CASCADE, related_name="balances")
    contract = models.ForeignKey("LeaseContract", on_delete=models.CASCADE, related_name="balances")
    kbk = models.CharField("КБК", max_length=20, blank=True)
    accrued = models.DecimalField("Начислено (нарастающим)", max_digits=18, decimal_places=2)
    paid = models.DecimalField("Оплачено (нарастающим)", max_digits=18, decimal_places=2)
    debt = models.DecimalField("Сальдо по основному долгу", max_digits=18, decimal_places=2)
    penalty_accrued = models.DecimalField("Пени начислено", max_digits=18, decimal_places=2)
    penalty_paid = models.DecimalField("Пени оплачено", max_digits=18, decimal_places=2)
    penalty_debt = models.DecimalField("Сальдо по пени", max_digits=18, decimal_places=2)

    class Meta:
        verbose_name = "Сальдо на дату закрытия"
        verbose_name_plural = "Сальдо на даты закрытия"
        constraints = [models.UniqueConstraint(fields=["closing", "contract", "kbk"], name="property_balance_uniq")]

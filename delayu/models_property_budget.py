"""P18. Бюджетный учёт: проводки по начислениям, поступлениям и имуществу казны, выгрузки в 1С и УУВП."""

from django.conf import settings
from django.db import models


class BudgetExport(models.Model):
    class Kind(models.TextChoices):
        ONEC = "onec", "Бухгалтерская справка для 1С (ф. 0504833)"
        UUVP = "uuvp", "Уведомления об уточнении вида и принадлежности платежа (ф. 0531852)"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField("Вид", max_length=8, choices=Kind.choices)
    number = models.CharField("Номер", max_length=32)
    period_from = models.DateField("Период с")
    period_to = models.DateField("Период по")
    count = models.PositiveIntegerField("Записей", default=0)
    total = models.DecimalField("Сумма", max_digits=18, decimal_places=2, default=0)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Выгрузка в бюджетный учёт"
        verbose_name_plural = "Выгрузки в бюджетный учёт"

    def __str__(self):
        return f"{self.get_kind_display()} № {self.number}"


class BudgetPosting(models.Model):
    class Operation(models.TextChoices):
        ACCRUAL = "accrual", "Начисление дохода"
        PENALTY = "penalty", "Начисление пени"
        RECEIPT = "receipt", "Поступление в погашение долга"
        RECEIPT_PENALTY = "receipt_penalty", "Поступление в погашение пени"
        TREASURY_IN = "treasury_in", "Принятие в казну"
        TREASURY_OUT = "treasury_out", "Выбытие из казны"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    date = models.DateField("Дата")
    operation = models.CharField("Операция", max_length=16, choices=Operation.choices)
    source = models.CharField("Источник", max_length=16)
    source_id = models.PositiveBigIntegerField()
    debit = models.CharField("Дебет", max_length=32)
    credit = models.CharField("Кредит", max_length=32)
    amount = models.DecimalField("Сумма", max_digits=18, decimal_places=2)
    kbk = models.CharField("КБК", max_length=20, blank=True)
    contract = models.ForeignKey("LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    description = models.CharField("Содержание", max_length=512)
    export = models.ForeignKey(BudgetExport, null=True, blank=True, on_delete=models.SET_NULL, related_name="postings")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("date", "pk")
        constraints = [models.UniqueConstraint(fields=["subsystem", "source", "source_id", "operation"],
                                               name="prop_budget_posting_uniq")]
        indexes = [models.Index(fields=["subsystem", "date"], name="prop_budget_date_idx")]
        verbose_name = "Бухгалтерская проводка"
        verbose_name_plural = "Бухгалтерские проводки"

    def __str__(self):
        return f"{self.date:%d.%m.%Y} Дт {self.debit} Кт {self.credit} {self.amount}"

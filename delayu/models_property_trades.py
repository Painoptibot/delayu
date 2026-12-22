"""P14. Приватизация и торги: прогнозный план (178-ФЗ), торги, лоты, заявки и задатки, преимущественное право (159-ФЗ)."""

from django.conf import settings
from django.db import models


class PrivatizationPlan(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Проект"
        APPROVED = "approved", "Утверждён"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="privatization_plans")
    year_from = models.PositiveSmallIntegerField("Плановый период с")
    year_to = models.PositiveSmallIntegerField("по")
    title = models.CharField("Наименование", max_length=512)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    approval_number = models.CharField("Номер решения об утверждении", max_length=64, blank=True)
    approval_date = models.DateField("Дата утверждения", null=True, blank=True)
    basis = models.ForeignKey("PropertyBasisDocument", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    expected_income = models.DecimalField("Прогноз поступлений, руб.", max_digits=18, decimal_places=2, null=True, blank=True)
    notes = models.TextField("Примечание", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-year_from", "-pk")
        verbose_name = "Прогнозный план приватизации"
        verbose_name_plural = "Прогнозные планы приватизации"

    def __str__(self):
        period = f"{self.year_from}" if self.year_from == self.year_to else f"{self.year_from}–{self.year_to}"
        return f"План приватизации на {period} гг."


class PrivatizationItem(models.Model):
    class Method(models.TextChoices):
        AUCTION = "auction", "Продажа на аукционе"
        PUBLIC_OFFER = "public_offer", "Продажа посредством публичного предложения"
        NO_PRICE = "no_price", "Продажа без объявления цены"
        CONTEST = "contest", "Продажа на конкурсе"
        PREEMPTIVE = "preemptive", "Реализация преимущественного права арендатора (159-ФЗ)"
        CAPITAL = "capital", "Внесение в уставный капитал АО"
        TRANSFORM = "transform", "Преобразование МУП в хозяйственное общество"

    class Status(models.TextChoices):
        PLANNED = "planned", "Запланировано"
        IN_PROGRESS = "in_progress", "Проводится продажа"
        OFFER_SENT = "offer_sent", "Направлено предложение арендатору"
        SOLD = "sold", "Приватизировано"
        NOT_SOLD = "not_sold", "Не продано"
        EXCLUDED = "excluded", "Исключено из плана"

    plan = models.ForeignKey(PrivatizationPlan, on_delete=models.CASCADE, related_name="items")
    object = models.ForeignKey("PropertyObject", on_delete=models.PROTECT, related_name="privatization_items",
                               verbose_name="Объект")
    method = models.CharField("Способ приватизации", max_length=16, choices=Method.choices, default=Method.AUCTION)
    quarter = models.PositiveSmallIntegerField("Квартал", null=True, blank=True)
    year = models.PositiveSmallIntegerField("Год", null=True, blank=True)
    expected_price = models.DecimalField("Ориентировочная цена, руб.", max_digits=18, decimal_places=2, null=True, blank=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.PLANNED)
    buyer = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                              verbose_name="Покупатель (арендатор)")
    appraisal_price = models.DecimalField("Рыночная стоимость по оценке, руб.", max_digits=18, decimal_places=2,
                                          null=True, blank=True)
    offer_sent_at = models.DateField("Предложение направлено", null=True, blank=True)
    offer_deadline = models.DateField("Срок принятия предложения", null=True, blank=True)
    installment_years = models.PositiveSmallIntegerField("Рассрочка, лет", null=True, blank=True)
    sale_price = models.DecimalField("Цена продажи, руб.", max_digits=18, decimal_places=2, null=True, blank=True)
    sale_date = models.DateField("Дата продажи", null=True, blank=True)
    notes = models.CharField("Примечание", max_length=512, blank=True)

    class Meta:
        ordering = ("pk",)
        constraints = [models.UniqueConstraint(fields=["plan", "object"], name="prop_priv_item_uniq")]
        verbose_name = "Объект плана приватизации"
        verbose_name_plural = "Объекты плана приватизации"

    def __str__(self):
        return f"{self.object} — {self.get_method_display()}"


class Auction(models.Model):
    class Purpose(models.TextChoices):
        SALE = "sale", "Продажа (приватизация) имущества"
        LEASE = "lease", "Право аренды имущества"
        LAND_SALE = "land_sale", "Продажа земельного участка"
        LAND_LEASE = "land_lease", "Право аренды земельного участка"
        NTO = "nto", "Право размещения НТО"

    class Form(models.TextChoices):
        AUCTION = "auction", "Аукцион"
        CONTEST = "contest", "Конкурс"
        PUBLIC_OFFER = "public_offer", "Публичное предложение"
        NO_PRICE = "no_price", "Продажа без объявления цены"

    class Status(models.TextChoices):
        DRAFT = "draft", "Подготовка"
        PUBLISHED = "published", "Приём заявок"
        REVIEW = "review", "Рассмотрение заявок"
        COMPLETED = "completed", "Подведены итоги"
        FAILED = "failed", "Не состоялись"
        CANCELLED = "cancelled", "Отменены"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="auctions")
    number = models.CharField("Номер торгов", max_length=32)
    purpose = models.CharField("Предмет", max_length=16, choices=Purpose.choices)
    form = models.CharField("Форма", max_length=16, choices=Form.choices, default=Form.AUCTION)
    electronic = models.BooleanField("В электронной форме", default=True)
    platform = models.CharField("Электронная площадка", max_length=255, blank=True, default="АО «Сбербанк-АСТ»")
    title = models.CharField("Наименование", max_length=512)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    decision = models.ForeignKey("PropertyDecision", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Решение о проведении")
    publish_date = models.DateField("Дата размещения извещения", null=True, blank=True)
    applications_from = models.DateField("Приём заявок с", null=True, blank=True)
    applications_to = models.DateField("Приём заявок по", null=True, blank=True)
    auction_date = models.DateField("Дата проведения", null=True, blank=True)
    notice_number = models.CharField("Номер извещения на ГИС Торги", max_length=64, blank=True)
    notes = models.TextField("Условия, примечание", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="prop_auction_number_uniq")]
        verbose_name = "Торги"
        verbose_name_plural = "Торги"

    def __str__(self):
        return f"{self.number} — {self.title}"


class AuctionLot(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Выставлен"
        SOLD = "sold", "Определён победитель"
        FAILED = "failed", "Не состоялся"
        CONTRACT = "contract", "Договор заключён"
        CANCELLED = "cancelled", "Снят с торгов"

    auction = models.ForeignKey(Auction, on_delete=models.CASCADE, related_name="lots")
    number = models.PositiveSmallIntegerField("Номер лота")
    object = models.ForeignKey("PropertyObject", on_delete=models.PROTECT, related_name="auction_lots", verbose_name="Объект")
    plan_item = models.ForeignKey(PrivatizationItem, null=True, blank=True, on_delete=models.SET_NULL, related_name="lots")
    start_price = models.DecimalField("Начальная цена, руб.", max_digits=18, decimal_places=2)
    step_percent = models.DecimalField("Шаг аукциона (понижения), %", max_digits=5, decimal_places=2, default=5)
    cutoff_percent = models.DecimalField("Цена отсечения, % от начальной", max_digits=5, decimal_places=2, default=50)
    deposit_percent = models.DecimalField("Задаток, % от начальной", max_digits=5, decimal_places=2, default=20)
    lease_years = models.PositiveSmallIntegerField("Срок аренды, лет", null=True, blank=True)
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.OPEN)
    final_price = models.DecimalField("Цена по итогам, руб.", max_digits=18, decimal_places=2, null=True, blank=True)
    protocol_date = models.DateField("Дата протокола", null=True, blank=True)
    fail_reason = models.CharField("Причина", max_length=512, blank=True)
    contract = models.ForeignKey("LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ("auction", "number")
        constraints = [models.UniqueConstraint(fields=["auction", "number"], name="prop_lot_number_uniq")]
        verbose_name = "Лот"
        verbose_name_plural = "Лоты"

    def __str__(self):
        return f"Лот {self.number}: {self.object}"

    @property
    def deposit_amount(self):
        return round(self.start_price * self.deposit_percent / 100, 2)

    @property
    def cutoff_price(self):
        return round(self.start_price * self.cutoff_percent / 100, 2)


class AuctionApplication(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Подана"
        ADMITTED = "admitted", "Допущен"
        REJECTED = "rejected", "Отказано в допуске"
        WITHDRAWN = "withdrawn", "Отозвана"
        WINNER = "winner", "Победитель"
        PARTICIPANT = "participant", "Участник"

    lot = models.ForeignKey(AuctionLot, on_delete=models.CASCADE, related_name="applications")
    applicant = models.ForeignKey("PropertySubject", on_delete=models.PROTECT, related_name="+", verbose_name="Заявитель")
    submitted_at = models.DateField("Дата подачи")
    deposit_paid_at = models.DateField("Задаток поступил", null=True, blank=True)
    deposit_return_due = models.DateField("Вернуть задаток до", null=True, blank=True)
    deposit_returned_at = models.DateField("Задаток возвращён", null=True, blank=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.SUBMITTED)
    reject_reason = models.CharField("Основание отказа", max_length=512, blank=True)
    bid = models.DecimalField("Предложение о цене, руб.", max_digits=18, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ("lot", "submitted_at", "pk")
        constraints = [models.UniqueConstraint(fields=["lot", "applicant"], name="prop_application_uniq")]
        verbose_name = "Заявка на участие"
        verbose_name_plural = "Заявки на участие"

    def __str__(self):
        return f"{self.applicant} — лот {self.lot.number}"

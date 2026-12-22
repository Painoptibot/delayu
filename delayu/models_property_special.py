"""P19. Особый учёт: бесхозяйное, выморочное, обращённое в собственность МО по решению суда.
P20. Земли многодетным семьям: учёт граждан, фонд участков, предоставление или выплата.
Перечень объектов по ст. 378.2 НК РФ: сверка регионального перечня с реестром.
"""

from django.conf import settings
from django.db import models


class SpecialCase(models.Model):
    class Kind(models.TextChoices):
        OWNERLESS = "ownerless", "Бесхозяйная недвижимость (ст. 225 ГК РФ)"
        ESCHEAT = "escheat", "Выморочное имущество (ст. 1151 ГК РФ)"
        MOVABLE = "movable", "Брошенная движимая вещь (ст. 226 ГК РФ)"
        COURT = "court", "Обращено в собственность МО по решению суда"

    class Status(models.TextChoices):
        IDENTIFIED = "identified", "Выявлено"
        ACCOUNTED = "accounted", "Принято на учёт"
        COURT = "court", "В суде"
        INHERITANCE = "inheritance", "Наследственное дело"
        RIGHT = "right", "Право МО признано"
        INCLUDED = "included", "Включено в реестр"
        CLOSED = "closed", "Снято (владелец найден, отказ)"

    class ObjectKind(models.TextChoices):
        LAND = "land", "Земельный участок"
        BUILDING = "building", "Здание"
        STRUCTURE = "structure", "Сооружение"
        PREMISE = "premise", "Помещение (квартира)"
        MOVABLE = "movable", "Движимое имущество"
        VEHICLE = "vehicle", "Транспортное средство"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    number = models.CharField("Номер дела", max_length=32)
    kind = models.CharField("Вид", max_length=12, choices=Kind.choices)
    status = models.CharField("Стадия", max_length=12, choices=Status.choices, default=Status.IDENTIFIED)
    object_kind = models.CharField("Вид объекта", max_length=12, choices=ObjectKind.choices)
    linear = models.BooleanField("Линейный объект", default=False,
                                 help_text="Для линейных объектов иск подаётся через 3 месяца после постановки на учёт")
    name = models.CharField("Наименование", max_length=512)
    cadastral_number = models.CharField("Кадастровый номер", max_length=64, blank=True)
    address = models.CharField("Адрес (местоположение)", max_length=1024, blank=True)
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    identified_at = models.DateField("Дата выявления")
    source = models.CharField("Источник сведений", max_length=512, blank=True)
    owner = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                              verbose_name="Прежний владелец (наследодатель)")
    death_date = models.DateField("Дата смерти наследодателя", null=True, blank=True)
    accounted_at = models.DateField("Принято на учёт Росреестром", null=True, blank=True)
    accounted_number = models.CharField("Номер записи об учёте", max_length=64, blank=True)
    notary = models.CharField("Нотариус", max_length=255, blank=True)
    inheritance_case = models.CharField("Наследственное дело", max_length=64, blank=True)
    certificate_number = models.CharField("Свидетельство о праве на наследство", max_length=64, blank=True)
    certificate_date = models.DateField("Дата свидетельства", null=True, blank=True)
    claim_date = models.DateField("Заявление в суд", null=True, blank=True)
    court = models.CharField("Суд", max_length=255, blank=True)
    court_case = models.CharField("Номер дела в суде", max_length=64, blank=True)
    court_decision_date = models.DateField("Решение суда вступило в силу", null=True, blank=True)
    right_number = models.CharField("Регистрация права МО", max_length=64, blank=True)
    right_date = models.DateField("Дата регистрации права МО", null=True, blank=True)
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               verbose_name="Объект реестра")
    close_reason = models.CharField("Основание снятия", max_length=512, blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Исполнитель")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-identified_at", "-pk")
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="prop_special_number_uniq")]
        verbose_name = "Дело особого учёта"
        verbose_name_plural = "Дела особого учёта"

    def __str__(self):
        return f"{self.number} — {self.name}"


class LargeFamily(models.Model):
    class Purpose(models.TextChoices):
        IZHS = "izhs", "Индивидуальное жилищное строительство"
        LPH = "lph", "Личное подсобное хозяйство"
        GARDEN = "garden", "Садоводство"

    class Status(models.TextChoices):
        QUEUED = "queued", "Состоит на учёте"
        OFFERED = "offered", "Предложен участок"
        ALLOTTED = "allotted", "Участок предоставлен"
        PAYMENT = "payment", "Выбрана денежная выплата"
        REMOVED = "removed", "Снят с учёта"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    queue_number = models.PositiveIntegerField("Номер в очереди")
    applicant = models.CharField("Заявитель (ФИО)", max_length=255)
    snils = models.CharField("СНИЛС", max_length=14, blank=True)
    address = models.CharField("Адрес регистрации", max_length=512, blank=True)
    phone = models.CharField("Телефон", max_length=64, blank=True)
    children = models.PositiveSmallIntegerField("Детей")
    purpose = models.CharField("Цель", max_length=8, choices=Purpose.choices, default=Purpose.IZHS)
    applied_at = models.DateField("Дата заявления")
    decision_number = models.CharField("Решение о постановке на учёт", max_length=64, blank=True)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.QUEUED)
    status_date = models.DateField("Дата статуса", null=True, blank=True)
    removal_reason = models.CharField("Основание снятия", max_length=512, blank=True)
    plot = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             verbose_name="Предоставленный участок")
    payment_amount = models.DecimalField("Сумма выплаты", max_digits=14, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("queue_number",)
        constraints = [models.UniqueConstraint(fields=["subsystem", "queue_number"], name="prop_family_queue_uniq")]
        verbose_name = "Многодетная семья на учёте"
        verbose_name_plural = "Многодетные семьи на учёте"

    def __str__(self):
        return f"№ {self.queue_number} {self.applicant}"


class LandOffer(models.Model):
    class Result(models.TextChoices):
        PENDING = "pending", "Ожидается ответ"
        ACCEPTED = "accepted", "Согласие"
        DECLINED = "declined", "Отказ"
        EXPIRED = "expired", "Нет ответа в срок"

    family = models.ForeignKey(LargeFamily, on_delete=models.CASCADE, related_name="offers")
    plot = models.ForeignKey("PropertyObject", on_delete=models.PROTECT, related_name="+", verbose_name="Участок")
    offered_at = models.DateField("Предложено")
    answer_due = models.DateField("Срок ответа")
    result = models.CharField("Результат", max_length=10, choices=Result.choices, default=Result.PENDING)
    answered_at = models.DateField("Дата ответа", null=True, blank=True)

    class Meta:
        ordering = ("-offered_at", "-pk")
        verbose_name = "Предложение участка"
        verbose_name_plural = "Предложения участков"


class TaxListImport(models.Model):
    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    year = models.PositiveSmallIntegerField("Налоговый период")
    act = models.CharField("Акт об утверждении перечня", max_length=255, blank=True)
    file_name = models.CharField("Файл", max_length=255, blank=True)
    total = models.PositiveIntegerField("Строк", default=0)
    matched = models.PositiveIntegerField("Найдено в реестре", default=0)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-year", "-created_at")
        verbose_name = "Перечень по ст. 378.2 НК РФ"
        verbose_name_plural = "Перечни по ст. 378.2 НК РФ"


class TaxListEntry(models.Model):
    source = models.ForeignKey(TaxListImport, on_delete=models.CASCADE, related_name="entries")
    row = models.PositiveIntegerField("Номер в перечне")
    cadastral_number = models.CharField("Кадастровый номер", max_length=64, db_index=True)
    address = models.CharField("Адрес", max_length=1024, blank=True)
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ("row",)
        verbose_name = "Строка перечня 378.2"
        verbose_name_plural = "Строки перечня 378.2"

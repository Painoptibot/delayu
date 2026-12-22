"""Процессы управления имуществом сверх учёта: решения, приватизация и торги, контроль, обращения (этап 11)."""

from django.conf import settings
from django.db import models


class PropertyCaseLog(models.Model):
    """Единый журнал хода дел модулей P13–P20: событие, документ, автор."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    entity = models.CharField("Вид дела", max_length=32)
    entity_id = models.PositiveIntegerField("Дело")
    date = models.DateField("Дата")
    title = models.CharField("Событие", max_length=255)
    note = models.TextField("Комментарий", blank=True)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("date", "pk")
        indexes = [models.Index(fields=["entity", "entity_id"], name="prop_caselog_entity_idx")]
        verbose_name = "Событие дела"
        verbose_name_plural = "Журнал дел"

    def __str__(self):
        return f"{self.date:%d.%m.%Y} {self.title}"


# --- P13. Решения --------------------------------------------------------------------------------

class PropertyDecision(models.Model):
    class Kind(models.TextChoices):
        ASSIGN_OPERATIVE = "assign_operative", "Закрепление на праве оперативного управления"
        ASSIGN_ECONOMIC = "assign_economic", "Закрепление на праве хозяйственного ведения"
        WITHDRAW = "withdraw", "Изъятие у правообладателя и включение в казну"
        WRITE_OFF = "write_off", "Списание"
        TRANSFER = "transfer", "Передача в собственность РФ, субъекта РФ, иного МО"
        FREE_USE = "free_use", "Передача в безвозмездное пользование"
        SMP_INCLUDE = "smp_include", "Включение в перечень имущества для поддержки МСП"
        SMP_EXCLUDE = "smp_exclude", "Исключение из перечня имущества для поддержки МСП"
        LAND_PERMANENT = "land_permanent", "Предоставление ЗУ в постоянное (бессрочное) пользование"
        LAND_SERVITUDE = "land_servitude", "Установление сервитута (публичного сервитута)"
        LAND_PERMITTED_USE = "land_permitted_use", "Изменение вида разрешённого использования ЗУ"
        LAND_SCHEME = "land_scheme", "Утверждение схемы расположения ЗУ"
        LAND_PRELIMINARY = "land_preliminary", "Предварительное согласование предоставления ЗУ"
        LAND_REDISTRIBUTION = "land_redistribution", "Перераспределение земельных участков"
        OTHER = "other", "Иное решение"

    class ActKind(models.TextChoices):
        ORDER = "order", "Распоряжение"
        RESOLUTION = "resolution", "Постановление"
        DECREE = "decree", "Приказ"

    class Status(models.TextChoices):
        DRAFT = "draft", "Проект"
        APPROVAL = "approval", "На согласовании"
        SIGNED = "signed", "Подписано"
        EXECUTED = "executed", "Исполнено"
        CANCELLED = "cancelled", "Отменено"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_decisions")
    number = models.CharField("Регистрационный номер проекта", max_length=32)
    kind = models.CharField("Вид решения", max_length=24, choices=Kind.choices)
    act_kind = models.CharField("Вид акта", max_length=16, choices=ActKind.choices, default=ActKind.ORDER)
    title = models.CharField("Заголовок", max_length=512)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    applicant = models.ForeignKey(
        "PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="Заявитель"
    )
    recipient = models.ForeignKey(
        "PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="Правообладатель (получатель)",
    )
    application_date = models.DateField("Дата заявления", null=True, blank=True)
    due_date = models.DateField("Срок подготовки", null=True, blank=True)
    act_number = models.CharField("Номер акта", max_length=64, blank=True)
    act_date = models.DateField("Дата акта", null=True, blank=True)
    issuer = models.CharField("Кем принят", max_length=255, default="Администрация муниципального образования город Краснодар")
    effective_date = models.DateField("Дата исполнения в реестре", null=True, blank=True)
    basis = models.ForeignKey(
        "PropertyBasisDocument", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Документ-основание",
    )
    notes = models.TextField("Обоснование", blank=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Исполнитель"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="prop_decision_number_uniq")]
        indexes = [models.Index(fields=["subsystem", "status"], name="prop_decision_status_idx")]
        verbose_name = "Решение по имуществу"
        verbose_name_plural = "Решения по имуществу"

    def __str__(self):
        return f"{self.number} — {self.get_kind_display()}"


class PropertyDecisionItem(models.Model):
    decision = models.ForeignKey(PropertyDecision, on_delete=models.CASCADE, related_name="items")
    object = models.ForeignKey(
        "PropertyObject", null=True, blank=True, on_delete=models.PROTECT, related_name="decision_items",
        verbose_name="Объект реестра",
    )
    description = models.CharField("Описание (для ЗУ, не учтённых в реестре)", max_length=512, blank=True)
    cadastral_number = models.CharField("Кадастровый номер / номер квартала", max_length=64, blank=True)
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    new_value = models.CharField("Новое значение (ВРИ и т.п.)", max_length=512, blank=True)
    executed = models.BooleanField("Исполнено", default=False)
    result = models.CharField("Результат исполнения", max_length=512, blank=True)

    class Meta:
        ordering = ("pk",)
        verbose_name = "Пункт решения"
        verbose_name_plural = "Пункты решения"

    def __str__(self):
        return str(self.object or self.description or self.cadastral_number)

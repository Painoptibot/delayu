"""P15. Контроль использования имущества и муниципальный земельный контроль (248-ФЗ)."""

from django.conf import settings
from django.db import models


class ControlEvent(models.Model):
    class Scope(models.TextChoices):
        PROPERTY = "property", "Контроль использования имущества"
        LAND = "land", "Муниципальный земельный контроль"

    class Kind(models.TextChoices):
        USE_CHECK = "use_check", "Проверка использования и сохранности имущества"
        INSPECTION = "inspection", "Выездное обследование"
        DOCUMENTARY = "documentary", "Документарная проверка"
        ONSITE = "onsite", "Выездная проверка"
        RAID = "raid", "Рейдовый осмотр"
        VISIT = "visit", "Профилактический визит"
        WARNING = "warning", "Предостережение о недопустимости нарушения"

    class Status(models.TextChoices):
        PLANNED = "planned", "Запланировано"
        IN_PROGRESS = "in_progress", "Проводится"
        ACT = "act", "Акт составлен"
        CLOSED = "closed", "Завершено"
        CANCELLED = "cancelled", "Отменено"

    class Result(models.TextChoices):
        NONE = "", "—"
        CLEAN = "clean", "Нарушений не выявлено"
        VIOLATIONS = "violations", "Выявлены нарушения"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="control_events")
    number = models.CharField("Номер", max_length=32)
    scope = models.CharField("Вид контроля", max_length=16, choices=Scope.choices, default=Scope.PROPERTY)
    kind = models.CharField("Мероприятие", max_length=16, choices=Kind.choices)
    planned = models.BooleanField("Плановое", default=False)
    basis = models.CharField("Основание", max_length=512, blank=True)
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.PROTECT, related_name="control_events",
                               verbose_name="Объект реестра")
    cadastral_number = models.CharField("Кадастровый номер", max_length=64, blank=True)
    address = models.CharField("Адрес (местоположение)", max_length=1024, blank=True)
    subject = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                verbose_name="Контролируемое лицо")
    contract = models.ForeignKey("LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Договор")
    date_from = models.DateField("Дата начала")
    date_to = models.DateField("Дата окончания")
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.PLANNED)
    erknm_number = models.CharField("Учётный номер в ЕРКНМ", max_length=32, blank=True)
    act_number = models.CharField("Номер акта", max_length=64, blank=True)
    act_date = models.DateField("Дата акта", null=True, blank=True)
    result = models.CharField("Результат", max_length=16, choices=Result.choices, blank=True)
    findings = models.TextField("Установлено", blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Инспектор")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-date_from", "-pk")
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="prop_control_number_uniq")]
        indexes = [models.Index(fields=["subsystem", "status"], name="prop_control_status_idx")]
        verbose_name = "Контрольное мероприятие"
        verbose_name_plural = "Контрольные мероприятия"

    def __str__(self):
        return f"{self.number} — {self.get_kind_display()}"


class ControlViolation(models.Model):
    class Kind(models.TextChoices):
        UNAUTHORIZED = "unauthorized", "Самовольное занятие (использование без прав)"
        MISUSE = "misuse", "Использование не по назначению (ВРИ, цели договора)"
        NON_USE = "non_use", "Неиспользование земельного участка"
        SUBLEASE = "sublease", "Передача третьим лицам без согласия"
        DAMAGE = "damage", "Ухудшение состояния, порча имущества"
        RECONSTRUCTION = "reconstruction", "Перепланировка, реконструкция без согласия"
        OTHER = "other", "Иное нарушение"

    class Status(models.TextChoices):
        FOUND = "found", "Выявлено"
        PRESCRIBED = "prescribed", "Выдано предписание"
        FIXED = "fixed", "Устранено"
        REFERRED = "referred", "Материалы направлены"

    event = models.ForeignKey(ControlEvent, on_delete=models.CASCADE, related_name="violations")
    kind = models.CharField("Вид нарушения", max_length=16, choices=Kind.choices)
    description = models.TextField("Описание")
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.FOUND)
    prescription_number = models.CharField("Номер предписания", max_length=64, blank=True)
    prescription_date = models.DateField("Дата предписания", null=True, blank=True)
    deadline = models.DateField("Срок устранения", null=True, blank=True)
    fixed_at = models.DateField("Устранено", null=True, blank=True)
    referred_to = models.CharField("Куда направлены материалы", max_length=255, blank=True)
    referred_at = models.DateField("Дата направления", null=True, blank=True)
    note = models.CharField("Примечание", max_length=512, blank=True)

    class Meta:
        ordering = ("pk",)
        verbose_name = "Нарушение"
        verbose_name_plural = "Нарушения"

    def __str__(self):
        return f"{self.get_kind_display()} ({self.event.number})"


class ControlPhoto(models.Model):
    event = models.ForeignKey(ControlEvent, on_delete=models.CASCADE, related_name="photos")
    violation = models.ForeignKey(ControlViolation, null=True, blank=True, on_delete=models.SET_NULL, related_name="photos",
                                  verbose_name="Нарушение")
    document = models.ForeignKey("DocumentFile", on_delete=models.PROTECT, related_name="+")
    lat = models.DecimalField("Широта", max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField("Долгота", max_digits=9, decimal_places=6, null=True, blank=True)
    accuracy = models.PositiveIntegerField("Точность, м", null=True, blank=True)
    taken_at = models.DateTimeField("Снято")
    note = models.CharField("Подпись", max_length=255, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("taken_at", "pk")
        verbose_name = "Фото обследования"
        verbose_name_plural = "Фото обследований"

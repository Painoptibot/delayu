"""Договоры о комплексном развитии территорий в контуре архитектуры края."""

from django.db import models

from delayu.models import Subsystem


class IrgigKrtContract(models.Model):
    class Stage(models.TextChoices):
        INTAKE = "intake", "Заявление и концепция"
        NOTE = "note", "Аналитическая записка"
        AGENCIES = "agencies", "Своды и ведомства"
        WG = "wg", "Рабочая группа"
        CONTRACT = "contract", "Договор"
        DPT = "dpt", "ДПТ"
        ADDENDUM = "addendum", "Доп. соглашение"
        BUILD = "build", "Реализация"

    class Risk(models.TextChoices):
        OK = "ok", "В сроке"
        SOON = "soon", "Срок близко"
        LATE = "late", "Просрочка"

    subsystem = models.ForeignKey(
        Subsystem, on_delete=models.CASCADE, related_name="irgig_krt_contracts"
    )
    number = models.CharField("Номер", max_length=32)
    title = models.CharField("Территория", max_length=255)
    municipality = models.CharField("Муниципалитет", max_length=128)
    holder = models.CharField("Правообладатель", max_length=255, blank=True)
    stage = models.CharField("Шаг", max_length=16, choices=Stage.choices)
    risk = models.CharField("Срок", max_length=8, choices=Risk.choices, default=Risk.OK)
    signed_on = models.DateField("Дата договора", null=True, blank=True)
    term_label = models.CharField("Подпись срока", max_length=120, blank=True)
    area_ha = models.DecimalField("Площадь, га", max_digits=8, decimal_places=1, default=0)
    housing_m2 = models.PositiveIntegerField("Жильё, м²", default=0)
    residents = models.PositiveIntegerField("Жители", default=0)
    green_ha = models.DecimalField("Озеленение, га", max_digits=8, decimal_places=1, default=0)
    obligations = models.CharField("Обязательства", max_length=255, blank=True)
    irgig_task = models.CharField("Шаг института", max_length=255, blank=True)
    dept_note = models.CharField("Что видно департаменту", max_length=255, blank=True)
    opened_on = models.DateField("Старт 70 дней", null=True, blank=True)
    dpt_started_on = models.DateField("Старт ДПТ", null=True, blank=True)
    lat = models.DecimalField("Широта", max_digits=8, decimal_places=5, null=True, blank=True)
    lng = models.DecimalField("Долгота", max_digits=8, decimal_places=5, null=True, blank=True)
    good_faith = models.CharField("Добросовестность", max_length=120, blank=True)
    good_faith_source = models.CharField("Источник отметки", max_length=255, blank=True)
    origin = models.CharField("Происхождение цифр", max_length=16, default="sample")

    class Meta:
        verbose_name = "Договор КРТ"
        verbose_name_plural = "Договоры КРТ"
        unique_together = [("subsystem", "number")]
        ordering = ["number"]

    def __str__(self):
        return f"{self.number} {self.title}"


class IrgigPzzDocument(models.Model):
    class Status(models.TextChoices):
        INTAKE = "intake", "Приём комплекта"
        FLK = "flk", "ФЛК"
        REVIEW = "review", "Экспертиза"
        REMARKS = "remarks", "Замечания"
        APPROVED = "approved", "Утверждён"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_pzz")
    number = models.CharField("Номер", max_length=32)
    municipality = models.CharField("Муниципалитет", max_length=128)
    title = models.CharField("Документ", max_length=255)
    version = models.CharField("Версия", max_length=32)
    status = models.CharField("Шаг", max_length=16, choices=Status.choices)
    vector_ok = models.BooleanField("Вектор", default=False)
    raster_ok = models.BooleanField("Растр", default=False)
    semantics_ok = models.BooleanField("Семантика", default=False)
    review_label = models.CharField("Пересмотр", max_length=120, blank=True)
    review_due = models.DateField("Контроль пересмотра", null=True, blank=True)
    note = models.CharField("Что проверяется", max_length=255, blank=True)
    attributes_ok = models.BooleanField("Атрибуты", default=False)
    changed_vector = models.BooleanField("В версии сменился вектор", default=False)
    changed_raster = models.BooleanField("В версии сменился растр", default=False)
    changed_semantics = models.BooleanField("В версии сменилась семантика", default=False)
    rgis_status = models.CharField("Публикация РГИС", max_length=120, blank=True)
    gml_ready = models.BooleanField("GML для ФГИС ТП", default=False)
    nspd_note = models.CharField("Сверка НСПД", max_length=255, blank=True)
    lat = models.DecimalField("Широта", max_digits=8, decimal_places=5, null=True, blank=True)
    lng = models.DecimalField("Долгота", max_digits=8, decimal_places=5, null=True, blank=True)

    class Meta:
        verbose_name = "Документ ПЗЗ"
        verbose_name_plural = "Документы ПЗЗ"
        ordering = ["number"]
        unique_together = [("subsystem", "number")]

    def __str__(self):
        return self.number


class IrgigNote(models.Model):
    class Kind(models.TextChoices):
        NOTE = "note", "Аналитическая записка"
        SVOD = "svod", "Сводное заключение"

    class Status(models.TextChoices):
        TYPICAL = "typical", "Типовые блоки"
        CASE = "case", "Данные дела"
        NORMS = "norms", "Нормы"
        READY = "ready", "Готово к выгрузке"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_notes")
    number = models.CharField("Дело", max_length=32)
    title = models.CharField("Тема", max_length=255)
    kind = models.CharField("Вид", max_length=8, choices=Kind.choices)
    status = models.CharField("Шаг", max_length=16, choices=Status.choices)
    typical = models.CharField("Типовые замечания", max_length=255, blank=True)
    individual = models.CharField("По этому делу", max_length=255, blank=True)
    norms = models.CharField("Нормы", max_length=255, blank=True)
    accepted = models.BooleanField("Принято", default=False)

    class Meta:
        verbose_name = "Записка или свод"
        verbose_name_plural = "Записки и своды"
        ordering = ["number", "kind"]

    def __str__(self):
        return f"{self.number} {self.get_kind_display()}"


class IrgigAssignment(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "Входящее"
        WORK = "work", "Поручение в работе"
        LATE = "late", "Срок вышел"
        DONE = "done", "Исполнено"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_assignments")
    number = models.CharField("Номер", max_length=32)
    title = models.CharField("Тема", max_length=255)
    source = models.CharField("Откуда", max_length=128)
    due_label = models.CharField("Срок", max_length=80)
    due_on = models.DateField("Контрольная дата", null=True, blank=True)
    status = models.CharField("Шаг", max_length=16, choices=Status.choices)
    owner = models.CharField("Кто ведёт", max_length=80)

    class Meta:
        verbose_name = "Поручение"
        verbose_name_plural = "Поручения"
        ordering = ["number"]
        unique_together = [("subsystem", "number")]

    def __str__(self):
        return self.number


class IrgigAgencyRequest(models.Model):
    class Lane(models.TextChoices):
        DAG = "dag", "Отдел ДАГ"
        AGENCY = "agency", "Краевое ведомство"

    class Status(models.TextChoices):
        SENT = "sent", "Запрос отправлен"
        WAIT = "wait", "Ждём ответ"
        LATE = "late", "Срок ответа вышел"
        ANSWERED = "answered", "Позиция получена"
        ESCALATED = "escalated", "Эскалация"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_agencies")
    case_number = models.CharField("Дело", max_length=32)
    agency = models.CharField("Кому", max_length=180)
    lane = models.CharField("Контур", max_length=16, choices=Lane.choices)
    term_days = models.PositiveSmallIntegerField("Срок, дни")
    status = models.CharField("Шаг", max_length=16, choices=Status.choices)
    subject = models.CharField("Вопрос", max_length=255, blank=True)
    request_text = models.CharField("Текст запроса", max_length=500, blank=True)
    position = models.CharField("Позиция", max_length=255, blank=True)
    sent_on = models.DateField("Дата запроса", null=True, blank=True)
    answered_on = models.DateField("Дата ответа", null=True, blank=True)

    class Meta:
        verbose_name = "Запрос ведомству"
        verbose_name_plural = "Запросы ведомствам"
        ordering = ["case_number", "agency"]

    def __str__(self):
        return f"{self.case_number} {self.agency}"


class IrgigMuniPackage(models.Model):
    class Status(models.TextChoices):
        RECEIVED = "received", "Поступило"
        CHECK = "check", "Проверка комплекта"
        REMARKS = "remarks", "Замечания муниципалитету"
        ACCEPTED = "accepted", "Принято"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_muni")
    municipality = models.CharField("Муниципалитет", max_length=128)
    subject = models.CharField("Предмет", max_length=255)
    kind = models.CharField("Вид", max_length=64)
    status = models.CharField("Шаг", max_length=16, choices=Status.choices)
    completeness = models.CharField("Комплект", max_length=255)
    remark = models.CharField("Ответ муниципалитету", max_length=255, blank=True)
    case_number = models.CharField("Дело", max_length=32, blank=True)

    class Meta:
        verbose_name = "Пакет муниципалитета"
        verbose_name_plural = "Пакеты муниципалитетов"
        ordering = ["municipality", "subject"]

    def __str__(self):
        return f"{self.municipality}: {self.subject}"


class IrgigChannelExchange(models.Model):
    class Channel(models.TextChoices):
        SMEV = "smev", "СМЭВ"
        RGIS = "rgis", "РГИС"
        GISOGD = "gisogd", "ГИСОГД края"

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        SENT = "sent", "Отправлено"
        RECEIVED = "received", "Ответ получен"
        REJECTED = "rejected", "Возврат"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_exchanges")
    channel = models.CharField("Канал", max_length=16, choices=Channel.choices)
    system_name = models.CharField("Система", max_length=128)
    subject = models.CharField("Предмет", max_length=255)
    related = models.CharField("Дело", max_length=64, blank=True)
    status = models.CharField("Шаг", max_length=16, choices=Status.choices)
    request_note = models.CharField("Запрос", max_length=255)
    response_note = models.CharField("Ответ", max_length=255, blank=True)

    class Meta:
        verbose_name = "Обмен"
        verbose_name_plural = "Обмены"
        ordering = ["channel", "system_name"]

    def __str__(self):
        return f"{self.get_channel_display()} {self.subject}"


class IrgigCaseEvent(models.Model):
    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_events")
    case_number = models.CharField("Дело", max_length=32)
    actor = models.CharField("Кто", max_length=120)
    action = models.CharField("Действие", max_length=255)
    comment = models.CharField("Комментарий", max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.case_number} {self.action}"


class IrgigKrtPaper(models.Model):
    class Kind(models.TextChoices):
        DECISION = "decision", "Решение о КРТ"
        CONTRACT = "contract", "Договор"
        ADDENDUM = "addendum", "Дополнительное соглашение"
        ENDING = "ending", "Расторжение"
        OPERATOR = "operator", "Соглашение с оператором"

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_papers")
    case_number = models.CharField("Дело", max_length=32)
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices)
    title = models.CharField("Название", max_length=255)
    status = models.CharField("Статус", max_length=80)

    class Meta:
        ordering = ["case_number", "kind"]

    def __str__(self):
        return f"{self.case_number} {self.title}"


class IrgigWorkGroup(models.Model):
    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="irgig_groups")
    case_number = models.CharField("Дело", max_length=32)
    agenda = models.CharField("Повестка", max_length=255, blank=True)
    protocol = models.CharField("Протокол", max_length=255, blank=True)
    remark = models.CharField("Замечание заявителю", max_length=255, blank=True)
    remark_closed = models.BooleanField("Замечание снято", default=False)

    class Meta:
        unique_together = [("subsystem", "case_number")]

    def __str__(self):
        return self.case_number

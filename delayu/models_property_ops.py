"""Операционные процессы контура имущества: очереди работ, преобразования, планы доходов, кампании."""

from django.conf import settings
from django.db import models

MONEY = {"max_digits": 18, "decimal_places": 2}

__all__ = [
    "PropertyEsuondBatch",
    "PropertyHolderCampaign",
    "PropertyHolderCampaignItem",
    "PropertyInteragencyPacket",
    "PropertyObjectTransform",
    "PropertyOpsQueue",
    "PropertyPublication",
    "PropertyRevenuePlan",
    "PropertyRevenuePlanLine",
    "PropertySubjectWatch",
    "PropertyTradeDeposit",
]


class PropertyOpsQueue(models.Model):
    """Единая очередь рабочих задач по реестру, доходам, контролю, взысканию."""

    class Kind(models.TextChoices):
        EGRN_DIFF = "egrn_diff", "Расхождение с ЕГРН"
        CONTRACT_GAP = "contract_gap", "Договор без начислений / истёкший"
        ACTUAL_USE = "actual_use", "Фактическое пользование"
        LOST_PAYMENT = "lost_payment", "Потерянный платёж"
        INDEXATION = "indexation", "Индексация к уведомлению"
        FREE_FUND = "free_fund", "Свободный объект казны"
        PUBLICATION = "publication", "Срок публикации торгов"
        SMP_REVIEW = "smp_review", "Перечень МСП: пересмотр"
        CONTROL_FOLLOWUP = "control_followup", "Контроль: предписание / направление"
        BANKRUPTCY = "bankruptcy", "Банкротство контрагента"
        FSSP = "fssp", "Исполнительное производство"
        RESTR_BREAK = "restr_break", "Срыв графика реструктуризации"
        HOLDER_INV = "holder_inv", "Инвентаризация балансодержателя"
        COST_MISMATCH = "cost_mismatch", "Расхождение стоимости"
        APPEAL_SLA = "appeal_sla", "Срыв срока обращения"
        FAMILY_MATCH = "family_match", "Подбор ЗУ многодетным"
        ESUOND = "esuond", "Обмен с ЕСУОНД"
        INTERAGENCY = "interagency", "Межведомственный пакет"
        DECISION_CONFLICT = "decision_conflict", "Конфликт при исполнении решения"
        NO_CADASTRE = "no_cadastre", "Объект без кадастрового номера"
        GEO_CHECK = "geo_check", "Пространственная проверка"

    class Status(models.TextChoices):
        OPEN = "open", "К работе"
        IN_PROGRESS = "in_progress", "В работе"
        DONE = "done", "Закрыто"
        DISMISSED = "dismissed", "Отклонено"

    class Priority(models.IntegerChoices):
        LOW = 30, "Низкий"
        NORMAL = 50, "Обычный"
        HIGH = 70, "Высокий"
        URGENT = 90, "Срочный"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_ops_queue")
    kind = models.CharField("Вид", max_length=24, choices=Kind.choices, db_index=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    priority = models.PositiveSmallIntegerField("Приоритет", choices=Priority.choices, default=Priority.NORMAL)
    title = models.CharField("Заголовок", max_length=255)
    body = models.TextField("Суть", blank=True)
    url = models.CharField("Ссылка", max_length=255, blank=True)
    due_date = models.DateField("Срок", null=True, blank=True, db_index=True)
    payload = models.JSONField("Данные", default=dict, blank=True)
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    contract = models.ForeignKey("LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    payment = models.ForeignKey("Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    subject = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    exchange = models.ForeignKey("PropertyExchange", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="+", verbose_name="Исполнитель")
    fingerprint = models.CharField("Ключ дедупликации", max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    resolution = models.CharField("Решение", max_length=512, blank=True)

    class Meta:
        verbose_name = "Задача операционной очереди"
        verbose_name_plural = "Очередь операционных задач"
        ordering = ("-priority", "due_date", "pk")
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "fingerprint"], name="property_ops_queue_uniq"),
        ]
        indexes = [models.Index(fields=["subsystem", "status", "kind"])]


class PropertyObjectTransform(models.Model):
    """Раздел, слияние или выделение части объекта с сохранением истории."""

    class Kind(models.TextChoices):
        SPLIT = "split", "Раздел"
        MERGE = "merge", "Слияние"
        EXTRACT = "extract", "Выделение части"

    class Status(models.TextChoices):
        DRAFT = "draft", "Проект"
        APPLIED = "applied", "Исполнено"
        CANCELLED = "cancelled", "Отменено"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_transforms")
    number = models.CharField("Номер", max_length=32)
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    day = models.DateField("Дата")
    note = models.TextField("Основание / комментарий", blank=True)
    source_ids = models.JSONField("Исходные объекты", default=list)
    result_ids = models.JSONField("Результирующие объекты", default=list)
    parts = models.JSONField("Части (площадь, кадастр, наименование)", default=list)
    basis = models.ForeignKey("PropertyBasisDocument", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Преобразование объекта"
        verbose_name_plural = "Преобразования объектов"
        ordering = ("-day", "-pk")


class PropertyRevenuePlan(models.Model):
    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_revenue_plans")
    year = models.PositiveSmallIntegerField("Год")
    title = models.CharField("Наименование", max_length=255, blank=True)
    approved = models.BooleanField("Утверждён", default=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "План неналоговых доходов"
        verbose_name_plural = "Планы неналоговых доходов"
        constraints = [models.UniqueConstraint(fields=["subsystem", "year"], name="property_revenue_plan_year")]
        ordering = ("-year",)


class PropertyRevenuePlanLine(models.Model):
    plan = models.ForeignKey(PropertyRevenuePlan, on_delete=models.CASCADE, related_name="lines")
    group = models.CharField("Группа договоров", max_length=32, blank=True)
    kbk = models.CharField("КБК", max_length=20, blank=True)
    label = models.CharField("Статья", max_length=255)
    amount = models.DecimalField("План на год, руб.", **MONEY)
    months = models.JSONField("План по месяцам (1–12)", default=list, blank=True)

    class Meta:
        ordering = ("pk",)
        verbose_name = "Строка плана доходов"
        verbose_name_plural = "Строки плана доходов"


class PropertyPublication(models.Model):
    """Календарь обязательных публикаций по торгам и извещениям."""

    class Kind(models.TextChoices):
        TRADE_NOTICE = "trade_notice", "Извещение о торгах"
        BUYOUT_159 = "buyout_159", "Извещение 159-ФЗ"
        LAND_101 = "land_101", "Извещение 101-ФЗ"
        PRIVATIZATION = "privatization", "Публикация плана приватизации"
        OTHER = "other", "Иное"

    class Status(models.TextChoices):
        PLANNED = "planned", "Запланировано"
        DONE = "done", "Опубликовано"
        OVERDUE = "overdue", "Просрочено"
        CANCELLED = "cancelled", "Отменено"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_publications")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices)
    title = models.CharField("Наименование", max_length=255)
    due_date = models.DateField("Срок публикации")
    published_at = models.DateField("Опубликовано", null=True, blank=True)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.PLANNED)
    url = models.CharField("Ссылка на карточку", max_length=255, blank=True)
    trade_id = models.PositiveIntegerField(null=True, blank=True)
    plan_id = models.PositiveIntegerField(null=True, blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField("Примечание", max_length=512, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("due_date", "pk")
        verbose_name = "Публикация"
        verbose_name_plural = "Календарь публикаций"


class PropertyTradeDeposit(models.Model):
    class Status(models.TextChoices):
        RECEIVED = "received", "Поступил"
        RETURNED = "returned", "Возвращён"
        KEPT = "kept", "Удержан (уклонение)"
        COUNTED = "counted", "Зачтён в оплату"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_trade_deposits")
    trade = models.ForeignKey("Auction", on_delete=models.CASCADE, related_name="deposits")
    applicant_name = models.CharField("Заявитель", max_length=255)
    amount = models.DecimalField("Сумма задатка, руб.", **MONEY)
    payment = models.ForeignKey("Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.RECEIVED)
    received_at = models.DateField("Дата поступления")
    closed_at = models.DateField("Дата возврата/удержания", null=True, blank=True)
    note = models.CharField("Примечание", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-received_at", "-pk")
        verbose_name = "Задаток по торгам"
        verbose_name_plural = "Задатки по торгам"


class PropertySubjectWatch(models.Model):
    """Наблюдение за контрагентом: банкротство, смена реквизитов, стоп автопретензий."""

    class Kind(models.TextChoices):
        BANKRUPTCY = "bankruptcy", "Банкротство"
        LIQUIDATION = "liquidation", "Ликвидация"
        REORG = "reorg", "Реорганизация"
        OTHER = "other", "Иное"

    class Status(models.TextChoices):
        ACTIVE = "active", "Действует"
        CLOSED = "closed", "Снято"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_subject_watches")
    subject = models.ForeignKey("PropertySubject", on_delete=models.CASCADE, related_name="watches")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices, default=Kind.BANKRUPTCY)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.ACTIVE)
    source = models.CharField("Источник", max_length=64, blank=True)
    case_number = models.CharField("Номер дела / сообщения", max_length=128, blank=True)
    stop_claims = models.BooleanField("Стоп автопретензий", default=True)
    stop_indexation = models.BooleanField("Стоп индексации", default=True)
    note = models.TextField("Примечание", blank=True)
    started_at = models.DateField("С")
    closed_at = models.DateField("По", null=True, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-started_at", "-pk")
        verbose_name = "Наблюдение за субъектом"
        verbose_name_plural = "Наблюдения за субъектами"
        indexes = [models.Index(fields=["subsystem", "status", "kind"])]


class PropertyHolderCampaign(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        OPEN = "open", "Идёт"
        CLOSED = "closed", "Завершена"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_holder_campaigns")
    year = models.PositiveSmallIntegerField("Год")
    title = models.CharField("Наименование", max_length=255)
    deadline = models.DateField("Срок ответа")
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-year", "-pk")
        verbose_name = "Кампания инвентаризации"
        verbose_name_plural = "Кампании инвентаризации"


class PropertyHolderCampaignItem(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Ожидает"
        CONFIRMED = "confirmed", "Подтверждено"
        CHANGED = "changed", "Есть изменения"
        MISSING = "missing", "Нет ответа"
        REVIEW = "review", "На проверке"

    campaign = models.ForeignKey(PropertyHolderCampaign, on_delete=models.CASCADE, related_name="items")
    holder = models.ForeignKey("PropertySubject", on_delete=models.PROTECT, related_name="+")
    object = models.ForeignKey("PropertyObject", on_delete=models.CASCADE, related_name="+")
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.PENDING)
    balance = models.DecimalField("Балансовая в реестре", null=True, blank=True, **MONEY)
    residual = models.DecimalField("Остаточная в реестре", null=True, blank=True, **MONEY)
    reported_balance = models.DecimalField("Балансовая от учреждения", null=True, blank=True, **MONEY)
    reported_residual = models.DecimalField("Остаточная от учреждения", null=True, blank=True, **MONEY)
    answered_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField("Примечание", max_length=512, blank=True)

    class Meta:
        ordering = ("holder__name", "object__reg_number")
        constraints = [
            models.UniqueConstraint(fields=["campaign", "object"], name="property_holder_campaign_obj"),
        ]
        verbose_name = "Позиция кампании инвентаризации"
        verbose_name_plural = "Позиции кампании инвентаризации"


class PropertyInteragencyPacket(models.Model):
    class Kind(models.TextChoices):
        PREV518 = "prev518", "518-ФЗ"
        HEIRLESS = "heirless", "Выморочное"
        OWNERLESS = "ownerless", "Бесхозяйное"
        OTHER = "other", "Иное"

    class Status(models.TextChoices):
        OPEN = "open", "В работе"
        DONE = "done", "Собран"
        CANCELLED = "cancelled", "Отменён"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_interagency")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.OPEN)
    title = models.CharField("Наименование", max_length=255)
    case_url = models.CharField("Карточка дела", max_length=255, blank=True)
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    subject = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    prev_case = models.ForeignKey("PropertyPrevRecordCase", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    special_case = models.ForeignKey("SpecialCase", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    requests = models.JSONField("Запросы и ответы", default=list)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Межведомственный пакет"
        verbose_name_plural = "Межведомственные пакеты"


class PropertyEsuondBatch(models.Model):
    class Direction(models.TextChoices):
        EXPORT = "export", "Выгрузка в ЕСУОНД"
        IMPORT = "import", "Загрузка из ЕСУОНД"
        ACK = "ack", "Квитирование"

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        SENT = "sent", "Отправлен"
        ACCEPTED = "accepted", "Принят"
        REJECTED = "rejected", "Отклонён"
        ERROR = "error", "Ошибка"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_esuond")
    direction = models.CharField("Направление", max_length=16, choices=Direction.choices)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    period = models.CharField("Период", max_length=32, blank=True)
    counts = models.JSONField("Счётчики", default=dict)
    payload = models.JSONField("Содержимое", default=dict)
    response = models.JSONField("Ответ", default=dict, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Пакет обмена с ЕСУОНД"
        verbose_name_plural = "Обмен с ЕСУОНД"

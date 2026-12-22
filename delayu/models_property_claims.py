"""Претензионно-исковая работа (P06): должники, претензии, иски, заседания, решения, исполнение, реструктуризация."""

from django.conf import settings
from django.db import models
from django.utils import timezone

__all__ = [
    "Claim",
    "ClaimBatch",
    "CourtDecision",
    "CourtHearing",
    "DebtorList",
    "DebtorSnapshot",
    "Enforcement",
    "EnforcementEvent",
    "Lawsuit",
    "Restructuring",
    "RestructuringItem",
]

MONEY = {"max_digits": 18, "decimal_places": 2}


class DebtorList(models.Model):
    """Сохранённый реестр должников на дату."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_debtor_lists")
    on_date = models.DateField("На дату")
    params = models.JSONField("Условия отбора", default=dict)
    count = models.PositiveIntegerField("Должников", default=0)
    debt = models.DecimalField("Долг, руб.", default=0, **MONEY)
    penalty = models.DecimalField("Пени, руб.", default=0, **MONEY)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Реестр должников"
        verbose_name_plural = "Реестры должников"

    def __str__(self):
        return f"Реестр должников на {self.on_date:%d.%m.%Y}"


class DebtorSnapshot(models.Model):
    debtor_list = models.ForeignKey(DebtorList, on_delete=models.CASCADE, related_name="rows")
    contract = models.ForeignKey("LeaseContract", on_delete=models.CASCADE, related_name="debtor_rows")
    tenant = models.ForeignKey("PropertySubject", on_delete=models.CASCADE, related_name="+")
    group = models.CharField("Группа", max_length=32, blank=True)
    debt = models.DecimalField("Основной долг, руб.", **MONEY)
    penalty = models.DecimalField("Пени, руб.", **MONEY)
    overdue_since = models.DateField("Просрочка с", null=True, blank=True)
    overdue_days = models.PositiveIntegerField("Дней просрочки", default=0)
    last_payment = models.DateField("Последняя оплата", null=True, blank=True)

    class Meta:
        ordering = ["debtor_list", "-debt"]
        verbose_name = "Строка реестра должников"
        verbose_name_plural = "Строки реестра должников"


class ClaimBatch(models.Model):
    """Пакет претензий, сформированных одной операцией."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_claim_batches")
    on_date = models.DateField("Расчёт на дату")
    count = models.PositiveIntegerField("Претензий", default=0)
    total = models.DecimalField("Сумма требований, руб.", default=0, **MONEY)
    skipped = models.JSONField("Пропущено", default=list)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Пакет претензий"
        verbose_name_plural = "Пакеты претензий"

    def __str__(self):
        return f"Пакет претензий от {timezone.localtime(self.created_at):%d.%m.%Y} ({self.count})"


class Claim(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Проект"
        SENT = "sent", "Направлена"
        DELIVERED = "delivered", "Получена должником"
        ANSWERED = "answered", "Получен ответ"
        PAID = "paid", "Исполнена"
        PARTIAL = "partial", "Исполнена частично"
        EXPIRED = "expired", "Не исполнена в срок"
        LAWSUIT = "lawsuit", "Передана в суд"
        CANCELLED = "cancelled", "Отозвана"

    OPEN = ("draft", "sent", "delivered", "answered", "partial", "expired")
    WAITING = ("sent", "delivered", "answered")

    class Delivery(models.TextChoices):
        POST = "post", "Заказное письмо с уведомлением"
        HAND = "hand", "Нарочно под подпись"
        EMAIL = "email", "Электронная почта"
        EDO = "edo", "Электронный документооборот"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_claims")
    number = models.CharField("Номер", max_length=32)
    date = models.DateField("Дата претензии")
    contract = models.ForeignKey("LeaseContract", on_delete=models.PROTECT, related_name="claims", verbose_name="Договор")
    tenant = models.ForeignKey("PropertySubject", on_delete=models.PROTECT, related_name="+", verbose_name="Должник")
    batch = models.ForeignKey(ClaimBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="claims")
    on_date = models.DateField("Задолженность на дату")
    debt = models.DecimalField("Основной долг, руб.", **MONEY)
    penalty = models.DecimalField("Пени, руб.", **MONEY)
    overdue_since = models.DateField("Просрочка с", null=True, blank=True)
    due_days = models.PositiveSmallIntegerField("Срок исполнения, дней", default=30)
    due_date = models.DateField("Исполнить до")
    delivery = models.CharField("Способ направления", max_length=8, choices=Delivery.choices, default=Delivery.POST)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.DRAFT)
    sent_at = models.DateField("Направлена", null=True, blank=True)
    tracking = models.CharField("Почтовый идентификатор", max_length=32, blank=True)
    delivered_at = models.DateField("Получена", null=True, blank=True)
    answered_at = models.DateField("Ответ от", null=True, blank=True)
    answer = models.TextField("Содержание ответа", blank=True)
    paid_after = models.DecimalField("Оплачено после претензии, руб.", default=0, **MONEY)
    checked_at = models.DateField("Исполнение проверено", null=True, blank=True)
    calc = models.JSONField("Расчёт", default=dict)
    correspondence = models.ForeignKey("Correspondence", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                       verbose_name="Исходящий")
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField("Примечание", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "Претензия"
        verbose_name_plural = "Претензии"
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="property_claim_number_uniq")]
        indexes = [models.Index(fields=["subsystem", "status", "due_date"])]

    def __str__(self):
        return f"Претензия № {self.number} от {self.date:%d.%m.%Y}"

    @property
    def total(self):
        return self.debt + self.penalty


class Lawsuit(models.Model):
    class CourtKind(models.TextChoices):
        ARBITRATION = "arbitration", "Арбитражный суд"
        GENERAL = "general", "Суд общей юрисдикции"
        MAGISTRATE = "magistrate", "Мировой судья"

    class Procedure(models.TextChoices):
        CLAIM = "claim", "Исковое производство"
        SIMPLIFIED = "simplified", "Упрощённое производство"
        ORDER = "order", "Приказное производство"

    class Status(models.TextChoices):
        PREPARING = "preparing", "Подготовка"
        FILED = "filed", "Подан в суд"
        ACCEPTED = "accepted", "Принят к производству"
        DECIDED = "decided", "Решение вынесено"
        APPEAL = "appeal", "Обжалование"
        ENFORCEMENT = "enforcement", "Исполнение"
        CLOSED = "closed", "Завершён"

    ACTIVE = ("preparing", "filed", "accepted", "decided", "appeal", "enforcement")

    class Result(models.TextChoices):
        WON = "won", "Удовлетворён полностью"
        PARTIAL = "partial", "Удовлетворён частично"
        LOST = "lost", "В иске отказано"
        SETTLED = "settled", "Мировое соглашение"
        WITHDRAWN = "withdrawn", "Отказ от иска, оставлен без рассмотрения"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_lawsuits")
    number = models.CharField("Внутренний номер", max_length=32)
    claim = models.ForeignKey(Claim, null=True, blank=True, on_delete=models.SET_NULL, related_name="lawsuits",
                              verbose_name="Претензия")
    contract = models.ForeignKey("LeaseContract", on_delete=models.PROTECT, related_name="lawsuits", verbose_name="Договор")
    defendant = models.ForeignKey("PropertySubject", on_delete=models.PROTECT, related_name="+", verbose_name="Ответчик")
    court_kind = models.CharField("Суд", max_length=12, choices=CourtKind.choices, default=CourtKind.ARBITRATION)
    court_name = models.CharField("Наименование суда", max_length=255)
    procedure = models.CharField("Порядок", max_length=12, choices=Procedure.choices, default=Procedure.CLAIM)
    case_number = models.CharField("Номер дела", max_length=64, blank=True)
    on_date = models.DateField("Расчёт на дату")
    debt = models.DecimalField("Основной долг, руб.", **MONEY)
    penalty = models.DecimalField("Пени, руб.", **MONEY)
    other = models.DecimalField("Иные требования, руб.", default=0, **MONEY)
    price = models.DecimalField("Цена иска, руб.", **MONEY)
    state_duty = models.DecimalField("Государственная пошлина, руб.", **MONEY)
    duty_exempt = models.BooleanField("Истец освобождён от уплаты госпошлины", default=True,
                                      help_text="Органы местного самоуправления — пп. 1.1 п. 1 ст. 333.37 НК РФ")
    penalty_until_paid = models.BooleanField("Требовать пени по день фактической оплаты", default=True)
    demands = models.TextField("Требования", blank=True)
    lawyer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               verbose_name="Ответственный юрист")
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.PREPARING)
    filed_at = models.DateField("Подан", null=True, blank=True)
    accepted_at = models.DateField("Принят к производству", null=True, blank=True)
    result = models.CharField("Итог", max_length=12, choices=Result.choices, blank=True)
    closed_at = models.DateField("Завершён", null=True, blank=True)
    calc = models.JSONField("Расчёт", default=dict)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Иск"
        verbose_name_plural = "Иски"
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="property_lawsuit_number_uniq")]
        indexes = [models.Index(fields=["subsystem", "status"])]

    def __str__(self):
        return f"Иск {self.number}" + (f" (дело № {self.case_number})" if self.case_number else "")


class CourtHearing(models.Model):
    class Instance(models.TextChoices):
        FIRST = "first", "Первая инстанция"
        APPEAL = "appeal", "Апелляция"
        CASSATION = "cassation", "Кассация"

    lawsuit = models.ForeignKey(Lawsuit, on_delete=models.CASCADE, related_name="hearings")
    starts_at = models.DateTimeField("Дата и время")
    instance = models.CharField("Инстанция", max_length=12, choices=Instance.choices, default=Instance.FIRST)
    kind = models.CharField("Вид заседания", max_length=128, blank=True, help_text="Предварительное, основное и т. п.")
    room = models.CharField("Зал", max_length=32, blank=True)
    judge = models.CharField("Судья", max_length=255, blank=True)
    result = models.TextField("Результат", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["starts_at"]
        verbose_name = "Судебное заседание"
        verbose_name_plural = "Судебные заседания"


class CourtDecision(models.Model):
    lawsuit = models.ForeignKey(Lawsuit, on_delete=models.CASCADE, related_name="decisions")
    instance = models.CharField("Инстанция", max_length=12, choices=CourtHearing.Instance.choices,
                                default=CourtHearing.Instance.FIRST)
    decided_at = models.DateField("Дата решения")
    effective_at = models.DateField("Вступило в силу", null=True, blank=True)
    result = models.CharField("Итог", max_length=12, choices=Lawsuit.Result.choices)
    awarded_debt = models.DecimalField("Взыскан основной долг, руб.", default=0, **MONEY)
    awarded_penalty = models.DecimalField("Взысканы пени, руб.", default=0, **MONEY)
    awarded_costs = models.DecimalField("Судебные расходы в пользу истца, руб.", default=0, **MONEY)
    duty_to_budget = models.DecimalField("Госпошлина с ответчика в доход бюджета, руб.", default=0, **MONEY)
    penalty_until_paid = models.BooleanField("Пени по день фактической оплаты", default=True)
    note = models.TextField("Резолютивная часть / примечание", blank=True)
    applied_at = models.DateTimeField("Отражено в расчётах", null=True, blank=True)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    applied = models.JSONField("Созданные начисления", default=list)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["lawsuit", "decided_at", "pk"]
        verbose_name = "Решение суда"
        verbose_name_plural = "Решения суда"


class Enforcement(models.Model):
    class Status(models.TextChoices):
        RECEIVED = "received", "Исполнительный лист получен"
        SENT = "sent", "Направлен в ФССП"
        STARTED = "started", "Исполнительное производство возбуждено"
        FINISHED = "finished", "Окончено фактическим исполнением"
        IMPOSSIBLE = "impossible", "Окончено: невозможно взыскать"
        RETURNED = "returned", "Лист возвращён взыскателю"
        RECALLED = "recalled", "Лист отозван"

    ACTIVE = ("received", "sent", "started")

    lawsuit = models.ForeignKey(Lawsuit, on_delete=models.CASCADE, related_name="enforcements")
    writ_number = models.CharField("Исполнительный лист (серия, номер)", max_length=64)
    writ_date = models.DateField("Дата выдачи листа")
    amount = models.DecimalField("Сумма по листу, руб.", **MONEY)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.RECEIVED)
    sent_at = models.DateField("Направлен в ФССП", null=True, blank=True)
    fssp_department = models.CharField("Отделение судебных приставов", max_length=255, blank=True)
    ip_number = models.CharField("Номер исполнительного производства", max_length=64, blank=True)
    ip_started_at = models.DateField("ИП возбуждено", null=True, blank=True)
    finished_at = models.DateField("Окончено", null=True, blank=True)
    note = models.TextField("Примечание", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-writ_date", "-pk"]
        verbose_name = "Исполнительное производство"
        verbose_name_plural = "Исполнительные производства"


class EnforcementEvent(models.Model):
    enforcement = models.ForeignKey(Enforcement, on_delete=models.CASCADE, related_name="events")
    date = models.DateField("Дата")
    text = models.CharField("Событие", max_length=512)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["enforcement", "date", "pk"]
        verbose_name = "Событие исполнительного производства"
        verbose_name_plural = "События исполнительного производства"


class Restructuring(models.Model):
    class Kind(models.TextChoices):
        RESTRUCTURING = "restructuring", "Реструктуризация задолженности"
        SETTLEMENT = "settlement", "Мировое соглашение"

    class Status(models.TextChoices):
        ACTIVE = "active", "Исполняется"
        COMPLETED = "completed", "Исполнено"
        VIOLATED = "violated", "Нарушен график"
        CANCELLED = "cancelled", "Расторгнуто"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_restructurings")
    contract = models.ForeignKey("LeaseContract", on_delete=models.PROTECT, related_name="restructurings", verbose_name="Договор")
    lawsuit = models.ForeignKey(Lawsuit, null=True, blank=True, on_delete=models.SET_NULL, related_name="restructurings",
                                verbose_name="Иск")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices, default=Kind.RESTRUCTURING)
    number = models.CharField("Номер соглашения", max_length=64)
    signed_at = models.DateField("Дата соглашения")
    amount = models.DecimalField("Сумма по графику, руб.", **MONEY)
    penalty_waived = models.DecimalField("Пени, от взыскания которых отказались, руб.", default=0, **MONEY)
    pause_penalty = models.BooleanField("Не начислять пени, пока график соблюдается", default=True)
    grace_days = models.PositiveSmallIntegerField("Допустимая задержка платежа, дней", default=5)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    violated_at = models.DateField("График нарушен", null=True, blank=True)
    completed_at = models.DateField("Исполнено", null=True, blank=True)
    note = models.TextField("Условия, примечание", blank=True)
    applied = models.JSONField("Отражено в расчётах", default=dict)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-signed_at", "-pk"]
        verbose_name = "Реструктуризация / мировое соглашение"
        verbose_name_plural = "Реструктуризации и мировые соглашения"

    def __str__(self):
        return f"{self.get_kind_display()} № {self.number} от {self.signed_at:%d.%m.%Y}"


class RestructuringItem(models.Model):
    restructuring = models.ForeignKey(Restructuring, on_delete=models.CASCADE, related_name="items")
    due_date = models.DateField("Срок платежа")
    amount = models.DecimalField("Сумма, руб.", **MONEY)

    class Meta:
        ordering = ["restructuring", "due_date"]
        verbose_name = "Платёж по графику"
        verbose_name_plural = "График платежей"

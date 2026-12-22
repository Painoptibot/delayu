"""Договоры (P03) и начисления (P04) контура «АИС Имущество»."""

from django.conf import settings
from django.db import models

__all__ = [
    "AccrualCalc",
    "CalcMethod",
    "CalcParameter",
    "CalcParameterValue",
    "FinancialObligation",
    "IndexationRun",
    "LeaseAgreement",
    "LeaseContract",
    "LeaseContractLink",
    "LeaseContractObject",
    "ObligationTerms",
    "PaymentSchedule",
    "PenaltyRule",
    "PropertyAccrual",
]


class LeaseContract(models.Model):
    class Kind(models.TextChoices):
        LEASE_TREASURY = "lease_treasury", "Аренда имущества казны"
        LEASE_HOLDER = "lease_holder", "Аренда имущества правообладателя"
        LEASE_LAND_MO = "lease_land_mo", "Аренда земельного участка МО"
        LEASE_LAND_UNDIV = "lease_land_undiv", "Аренда ЗУ (неразграниченная собственность)"
        FREE_USE = "free_use", "Безвозмездное пользование"
        SERVITUDE = "servitude", "Соглашение о сервитуте"
        SALE_INSTALLMENT = "sale_installment", "Купля-продажа с рассрочкой (159-ФЗ)"
        NTO = "nto", "Размещение НТО"
        ACTUAL_USE = "actual_use", "Фактическое пользование без договора"

    class Status(models.TextChoices):
        DRAFT = "draft", "Проект"
        ACTIVE = "active", "Действует"
        TERMINATED = "terminated", "Расторгнут"
        EXPIRED = "expired", "Истёк"
        ARCHIVE = "archive", "Архив"

    class Basis(models.TextChoices):
        AUCTION = "auction", "По итогам торгов"
        NO_AUCTION = "no_auction", "Без торгов"
        PREFERENCE = "preference", "Муниципальная преференция"
        OTHER = "other", "Иное"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_contracts")
    number = models.CharField("Номер договора", max_length=64)
    signed_at = models.DateField("Дата заключения")
    kind = models.CharField("Вид договора", max_length=24, choices=Kind.choices)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    basis = models.CharField("Основание заключения", max_length=16, choices=Basis.choices, default=Basis.NO_AUCTION)
    lessor = models.ForeignKey(
        "PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="contracts_as_lessor",
        verbose_name="Арендодатель (ссудодатель, продавец)",
    )
    tenant = models.ForeignKey(
        "PropertySubject", on_delete=models.PROTECT, related_name="contracts_as_tenant",
        verbose_name="Арендатор (пользователь, покупатель)",
    )
    date_from = models.DateField("Срок действия с")
    date_to = models.DateField("Срок действия по", null=True, blank=True)
    purpose = models.CharField("Цель использования", max_length=512, blank=True)
    egrn_number = models.CharField("Номер регистрации в ЕГРН", max_length=64, blank=True)
    terminated_at = models.DateField("Дата прекращения", null=True, blank=True)
    termination_reason = models.CharField("Основание прекращения", max_length=512, blank=True)
    notes = models.TextField("Примечание", blank=True)
    legacy_id = models.CharField("Ключ в ПК SAUMI", max_length=64, blank=True, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Договор"
        verbose_name_plural = "Договоры"
        ordering = ["-signed_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "number"], name="property_contract_number_uniq"),
        ]
        indexes = [models.Index(fields=["subsystem", "status", "kind"]), models.Index(fields=["subsystem", "date_to"])]

    def __str__(self):
        return f"№ {self.number} от {self.signed_at:%d.%m.%Y}"

    def end_date(self):
        return self.terminated_at or self.date_to


class LeaseContractObject(models.Model):
    contract = models.ForeignKey(LeaseContract, on_delete=models.CASCADE, related_name="items")
    object = models.ForeignKey("PropertyObject", on_delete=models.PROTECT, related_name="contract_items", verbose_name="Объект")
    area = models.DecimalField("Площадь по договору, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    purpose = models.CharField("Цель использования", max_length=512, blank=True)
    date_from = models.DateField("С", null=True, blank=True)
    date_to = models.DateField("По", null=True, blank=True)

    class Meta:
        verbose_name = "Объект договора"
        verbose_name_plural = "Объекты договора"


class LeaseAgreement(models.Model):
    contract = models.ForeignKey(LeaseContract, on_delete=models.CASCADE, related_name="agreements")
    number = models.CharField("Номер ДС", max_length=64)
    signed_at = models.DateField("Дата подписания")
    effective_from = models.DateField("Вступает в силу с")
    description = models.TextField("Что меняет", blank=True)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Дополнительное соглашение"
        verbose_name_plural = "Дополнительные соглашения"
        ordering = ["contract", "effective_from", "pk"]

    def __str__(self):
        return f"ДС № {self.number} от {self.signed_at:%d.%m.%Y}"


class LeaseContractLink(models.Model):
    class Kind(models.TextChoices):
        ASSIGNMENT = "assignment", "Переуступка прав"
        RENEWAL = "renewal", "Перезаключение"
        SUCCESSION = "succession", "Правопреемство"

    from_contract = models.ForeignKey(LeaseContract, on_delete=models.CASCADE, related_name="links_out")
    to_contract = models.ForeignKey(LeaseContract, on_delete=models.CASCADE, related_name="links_in")
    kind = models.CharField("Вид связи", max_length=16, choices=Kind.choices)

    class Meta:
        verbose_name = "Связь договоров"
        verbose_name_plural = "Связи договоров"


class CalcParameter(models.Model):
    """Справочный параметр с датами действия значений (ставки, коэффициенты, индексы, ключевая ставка)."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_calc_params")
    code = models.SlugField("Код (имя в формуле)", max_length=64)
    name = models.CharField("Наименование", max_length=255)
    unit = models.CharField("Единица", max_length=32, blank=True)
    npa = models.CharField("НПА", max_length=512, blank=True)

    class Meta:
        verbose_name = "Параметр расчёта"
        verbose_name_plural = "Параметры расчёта"
        ordering = ["code"]
        constraints = [models.UniqueConstraint(fields=["subsystem", "code"], name="property_calc_param_uniq")]

    def __str__(self):
        return f"{self.code} — {self.name}"


class CalcParameterValue(models.Model):
    parameter = models.ForeignKey(CalcParameter, on_delete=models.CASCADE, related_name="values")
    valid_from = models.DateField("Действует с")
    value = models.DecimalField("Значение", max_digits=20, decimal_places=6)
    npa = models.CharField("НПА", max_length=512, blank=True)

    class Meta:
        verbose_name = "Значение параметра"
        verbose_name_plural = "Значения параметров"
        ordering = ["parameter", "-valid_from"]
        constraints = [models.UniqueConstraint(fields=["parameter", "valid_from"], name="property_calc_param_value_uniq")]


class CalcMethod(models.Model):
    """Методика: формула годового размера платы из параметров договора и справочных параметров."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_calc_methods")
    code = models.SlugField("Код", max_length=64)
    name = models.CharField("Наименование", max_length=255)
    npa = models.CharField("НПА", max_length=512, blank=True)
    formula = models.TextField("Формула годового размера платы")
    contract_params = models.JSONField(
        "Параметры договора", default=list, blank=True,
        help_text="Список [{\"code\": \"area\", \"label\": \"Площадь, кв. м\"}] — вводятся в договоре",
    )
    contract_kinds = models.JSONField("Виды договоров", default=list, blank=True)
    date_from = models.DateField("Действует с", null=True, blank=True)
    date_to = models.DateField("Действует по", null=True, blank=True)
    is_active = models.BooleanField("Действует", default=True)

    class Meta:
        verbose_name = "Методика расчёта"
        verbose_name_plural = "Методики расчёта"
        ordering = ["code"]
        constraints = [models.UniqueConstraint(fields=["subsystem", "code"], name="property_calc_method_uniq")]

    def __str__(self):
        return self.name


class PenaltyRule(models.Model):
    class Kind(models.TextChoices):
        KEY_RATE_FRACTION = "key_rate_fraction", "Доля ключевой ставки ЦБ за день"
        PERCENT_PER_DAY = "percent_per_day", "Процент в день"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_penalty_rules")
    code = models.SlugField("Код", max_length=64)
    name = models.CharField("Наименование", max_length=255)
    kind = models.CharField("Вид", max_length=24, choices=Kind.choices, default=Kind.KEY_RATE_FRACTION)
    value = models.DecimalField(
        "Значение", max_digits=10, decimal_places=4,
        help_text="Для доли ключевой ставки — знаменатель (300 = 1/300); для процента — % в день",
    )
    grace_days = models.PositiveIntegerField("Льготных дней", default=0)
    moratoriums = models.JSONField("Периоды моратория", default=list, blank=True, help_text="[[\"2022-04-01\", \"2022-10-01\"]]")

    class Meta:
        verbose_name = "Правило пени"
        verbose_name_plural = "Правила пени"
        constraints = [models.UniqueConstraint(fields=["subsystem", "code"], name="property_penalty_rule_uniq")]

    def __str__(self):
        return self.name


class FinancialObligation(models.Model):
    class Kind(models.TextChoices):
        RENT = "rent", "Арендная плата"
        SERVITUDE = "servitude", "Плата за сервитут"
        SALE = "sale", "Выкупная цена"
        NTO = "nto", "Плата за размещение НТО"
        UNJUST = "unjust", "Неосновательное обогащение"
        COURT = "court", "Судебные расходы"

    class Periodicity(models.TextChoices):
        MONTH = "month", "Ежемесячно"
        QUARTER = "quarter", "Ежеквартально"
        HALF = "half", "Раз в полугодие"
        YEAR = "year", "Ежегодно"

    class DueRule(models.TextChoices):
        ADVANCE = "advance", "До N-го числа первого месяца периода"
        ARREARS = "arrears", "До N-го числа месяца, следующего за периодом"

    contract = models.ForeignKey(LeaseContract, on_delete=models.CASCADE, related_name="obligations")
    kind = models.CharField("Вид платы", max_length=16, choices=Kind.choices, default=Kind.RENT)
    method = models.ForeignKey(CalcMethod, null=True, blank=True, on_delete=models.PROTECT, related_name="obligations", verbose_name="Методика")
    periodicity = models.CharField("Периодичность", max_length=8, choices=Periodicity.choices, default=Periodicity.MONTH)
    due_rule = models.CharField("Срок оплаты", max_length=8, choices=DueRule.choices, default=DueRule.ADVANCE)
    due_day = models.PositiveSmallIntegerField("Число месяца", default=10)
    kbk = models.CharField("КБК", max_length=20, blank=True)
    oktmo = models.CharField("ОКТМО", max_length=11, blank=True)
    penalty_rule = models.ForeignKey(PenaltyRule, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Правило пени")
    date_from = models.DateField("Начисляется с")
    date_to = models.DateField("Начисляется по", null=True, blank=True)
    accrued_to = models.DateField("Начислено по", null=True, blank=True)
    penalty_pauses = models.JSONField(
        "Периоды без начисления пени", default=list, blank=True,
        help_text="[{\"from\": \"2027-03-01\", \"to\": null, \"reason\": \"Реструктуризация № 5\"}]; to — не включительно",
    )

    class Meta:
        verbose_name = "Финансовое обязательство"
        verbose_name_plural = "Финансовые обязательства"
        ordering = ["contract", "pk"]

    def __str__(self):
        return f"{self.get_kind_display()} по договору {self.contract}"


class ObligationTerms(models.Model):
    """Редакция условий обязательства с даты: значения параметров договора (ДС, индексация)."""

    obligation = models.ForeignKey(FinancialObligation, on_delete=models.CASCADE, related_name="terms")
    valid_from = models.DateField("Действует с")
    params = models.JSONField("Параметры договора", default=dict)
    agreement = models.ForeignKey(LeaseAgreement, null=True, blank=True, on_delete=models.SET_NULL, related_name="terms")
    indexation = models.ForeignKey("IndexationRun", null=True, blank=True, on_delete=models.CASCADE, related_name="terms")
    note = models.CharField("Комментарий", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Редакция условий"
        verbose_name_plural = "Редакции условий"
        ordering = ["obligation", "valid_from", "pk"]
        constraints = [models.UniqueConstraint(fields=["obligation", "valid_from"], name="property_terms_date_uniq")]


class PropertyAccrual(models.Model):
    class Kind(models.TextChoices):
        PRINCIPAL = "principal", "Основной платёж"
        PENALTY = "penalty", "Пени"
        INTEREST = "interest", "Проценты за рассрочку"
        ADJUSTMENT = "adjustment", "Корректировка"
        OPENING = "opening", "Входящее сальдо долга (перенос)"
        OPENING_PENALTY = "opening_penalty", "Входящее сальдо пени (перенос)"
        COURT_COSTS = "court_costs", "Судебные расходы по решению суда"
        PENALTY_COURT = "penalty_court", "Корректировка пени (решение суда, соглашение)"

    DEBT_KINDS = ("principal", "interest", "adjustment", "opening", "court_costs")
    PENALTY_KINDS = ("penalty", "opening_penalty", "penalty_court")

    obligation = models.ForeignKey(FinancialObligation, on_delete=models.CASCADE, related_name="accruals")
    contract = models.ForeignKey(LeaseContract, on_delete=models.CASCADE, related_name="accruals")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices, default=Kind.PRINCIPAL)
    period_from = models.DateField("Период с")
    period_to = models.DateField("Период по")
    due_date = models.DateField("Срок оплаты")
    posted_on = models.DateField("Дата учёта", null=True, blank=True, db_index=True,
                                 help_text="Дата в оборотах; не раньше дня после закрытого периода")
    amount = models.DecimalField("Сумма, руб.", max_digits=18, decimal_places=2)
    adjusts = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="adjustments", verbose_name="Корректирует")
    reason = models.CharField("Основание", max_length=512, blank=True)
    uin = models.CharField("УИН", max_length=25, blank=True, db_index=True)
    gis_gmp_status = models.CharField("Статус в ГИС ГМП", max_length=16, blank=True)
    gis_gmp_amount = models.DecimalField("Сумма начисления в ГИС ГМП", max_digits=18, decimal_places=2, null=True,
                                         blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Начисление"
        verbose_name_plural = "Начисления"
        ordering = ["contract", "period_from", "pk"]
        indexes = [models.Index(fields=["obligation", "kind", "period_from"]), models.Index(fields=["contract", "due_date"])]


class AccrualCalc(models.Model):
    """Протокол расчёта начисления — для проверки пользователем и для суда."""

    accrual = models.OneToOneField(PropertyAccrual, on_delete=models.CASCADE, related_name="calc")
    formula = models.TextField("Формула", blank=True)
    segments = models.JSONField("Отрезки расчёта", default=list)
    text = models.TextField("Протокол")


class PaymentSchedule(models.Model):
    """График платежей (рассрочка по 159-ФЗ): плановые суммы основного долга и процентов."""

    obligation = models.ForeignKey(FinancialObligation, on_delete=models.CASCADE, related_name="schedule")
    due_date = models.DateField("Срок")
    principal = models.DecimalField("Основной долг, руб.", max_digits=18, decimal_places=2)
    interest = models.DecimalField("Проценты, руб.", max_digits=18, decimal_places=2, default=0)
    balance_after = models.DecimalField("Остаток после платежа, руб.", max_digits=18, decimal_places=2)
    is_early = models.BooleanField("Досрочное погашение", default=False)

    class Meta:
        verbose_name = "Строка графика"
        verbose_name_plural = "График платежей"
        ordering = ["obligation", "due_date", "pk"]


class IndexationRun(models.Model):
    class Status(models.TextChoices):
        APPLIED = "applied", "Применена"
        ROLLED_BACK = "rolled_back", "Отменена"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_indexations")
    effective_from = models.DateField("Индексация с")
    param_code = models.CharField("Индексируемый параметр договора", max_length=64)
    coefficient = models.DecimalField("Коэффициент", max_digits=10, decimal_places=6)
    filters = models.JSONField("Отбор договоров", default=dict)
    items = models.JSONField("Результат", default=list)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.APPLIED)
    note = models.CharField("Основание", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    rolled_back_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Массовая индексация"
        verbose_name_plural = "Массовые индексации"
        ordering = ["-created_at"]

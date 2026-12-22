"""Доменные модели контура «АИС Имущество» (industry_template="property")."""

from django.conf import settings
from django.db import models

__all__ = [
    "PropertyAttachment",
    "PropertyBasisDocument",
    "PropertyCounter",
    "PropertyDisposal",
    "PropertyEncumbrance",
    "PropertyExtract",
    "PropertyImportBatch",
    "PropertyLegalState",
    "PropertyLink",
    "PropertyObject",
    "PropertyPrevRecordCase",
    "PropertyPrevRecordEvent",
    "PropertyRight",
    "PropertySubject",
    "PropertySubjectVersion",
    "PropertyValue",
    "PropertyVersion",
]


class PropertySubject(models.Model):
    class Kind(models.TextChoices):
        LEGAL = "legal", "Юридическое лицо"
        ENTREPRENEUR = "entrepreneur", "Индивидуальный предприниматель"
        PERSON = "person", "Физическое лицо"
        PUBLIC = "public", "Орган власти, публично-правовое образование"
        FOREIGN = "foreign", "Иностранное лицо"

    class LegalForm(models.TextChoices):
        NONE = "", "—"
        MUP = "mup", "Унитарное предприятие"
        MKU = "mku", "Казённое учреждение"
        MBU = "mbu", "Бюджетное учреждение"
        MAU = "mau", "Автономное учреждение"
        COMPANY = "company", "Хозяйственное общество"
        OTHER = "other", "Иная"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_subjects")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices, default=Kind.LEGAL)
    legal_form = models.CharField("Организационно-правовая форма", max_length=16, choices=LegalForm.choices, blank=True)
    name = models.CharField("Полное наименование / ФИО", max_length=512)
    short_name = models.CharField("Краткое наименование", max_length=255, blank=True)
    inn = models.CharField("ИНН", max_length=12, blank=True, db_index=True)
    kpp = models.CharField("КПП", max_length=9, blank=True)
    ogrn = models.CharField("ОГРН / ОГРНИП", max_length=15, blank=True)
    snils = models.CharField("СНИЛС", max_length=14, blank=True)
    identity_document = models.CharField("Документ, удостоверяющий личность", max_length=255, blank=True)
    legal_address = models.CharField("Адрес (место нахождения)", max_length=512, blank=True)
    postal_address = models.CharField("Почтовый адрес", max_length=512, blank=True)
    phone = models.CharField("Телефон", max_length=64, blank=True)
    email = models.EmailField("Электронная почта", blank=True)
    bank_details = models.JSONField("Банковские реквизиты", default=dict, blank=True)
    is_balance_holder = models.BooleanField("Балансодержатель", default=False)
    organization = models.ForeignKey(
        "Organization",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="property_subjects",
        verbose_name="Организация в контуре (для кабинета)",
    )
    is_active = models.BooleanField("Действует", default=True)
    legacy_id = models.CharField("Ключ в ПК SAUMI", max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Субъект"
        verbose_name_plural = "Субъекты"
        ordering = ["name"]
        indexes = [models.Index(fields=["subsystem", "kind"])]

    def __str__(self):
        return self.short_name or self.name


class PropertyBasisDocument(models.Model):
    class Kind(models.TextChoices):
        RESOLUTION = "resolution", "Постановление"
        ORDER = "order", "Распоряжение / приказ"
        DECISION = "decision", "Решение"
        COURT = "court", "Решение суда"
        CONTRACT = "contract", "Договор"
        ACT = "act", "Акт приёма-передачи"
        EGRN = "egrn", "Выписка из ЕГРН"
        OTHER = "other", "Иной документ"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_basis_documents")
    kind = models.CharField("Вид документа", max_length=16, choices=Kind.choices, default=Kind.RESOLUTION)
    number = models.CharField("Номер", max_length=128, blank=True)
    date = models.DateField("Дата", null=True, blank=True)
    issuer = models.CharField("Кем принят / выдан", max_length=255, blank=True)
    title = models.CharField("Наименование", max_length=512, blank=True)
    document = models.ForeignKey(
        "DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Файл"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Документ-основание"
        verbose_name_plural = "Документы-основания"
        ordering = ["-date", "-pk"]

    def __str__(self):
        parts = [self.get_kind_display()]
        if self.number:
            parts.append(f"№ {self.number}")
        if self.date:
            parts.append(f"от {self.date:%d.%m.%Y}")
        return " ".join(parts)


class PropertyObject(models.Model):
    class Kind(models.TextChoices):
        LAND = "land", "Земельный участок"
        BUILDING = "building", "Здание"
        STRUCTURE = "structure", "Сооружение"
        UNFINISHED = "unfinished", "Объект незавершённого строительства"
        ENK = "enk", "Единый недвижимый комплекс"
        PREMISE = "premise", "Помещение"
        PARKING = "parking", "Машино-место"
        VESSEL = "vessel", "Воздушное, морское судно, судно внутреннего плавания"
        SHARES = "shares", "Акции"
        STAKE = "stake", "Доля (вклад) в уставном капитале"
        MOVABLE = "movable", "Движимое имущество"
        VEHICLE = "vehicle", "Транспортное средство"
        COMMON_SHARE = "common_share", "Доля в праве общей долевой собственности"

    class Status(models.TextChoices):
        ACTIVE = "active", "В реестре"
        EXCLUDED = "excluded", "Исключён из реестра"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_objects")
    reg_number = models.CharField("Реестровый номер", max_length=32)
    kind = models.CharField("Вид объекта", max_length=16, choices=Kind.choices)
    subsection = models.CharField("Подраздел реестра (163н)", max_length=4, db_index=True)
    name = models.CharField("Наименование", max_length=512)
    address = models.CharField("Адрес (местоположение)", max_length=1024, blank=True)
    gar_guid = models.CharField("Адрес в ГАР (GUID)", max_length=36, blank=True, db_index=True)
    cadastral_number = models.CharField("Кадастровый (условный) номер", max_length=64, blank=True, db_index=True)
    oktmo = models.CharField("ОКТМО", max_length=11, blank=True)
    okof = models.CharField("ОКОФ", max_length=32, blank=True)
    purpose = models.CharField("Назначение / вид разрешённого использования", max_length=512, blank=True)
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    length_m = models.DecimalField("Протяжённость, м", max_digits=14, decimal_places=2, null=True, blank=True)
    attrs = models.JSONField("Сведения по виду объекта", default=dict, blank=True)
    in_treasury = models.BooleanField("В казне", default=False)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.ACTIVE)
    included_at = models.DateField("Дата включения в реестр")
    excluded_at = models.DateField("Дата исключения из реестра", null=True, blank=True)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children",
        verbose_name="Входит в состав объекта",
    )
    holder = models.ForeignKey(
        PropertySubject, null=True, blank=True, on_delete=models.SET_NULL, related_name="held_objects",
        verbose_name="Правообладатель (текущий)",
    )
    legacy_id = models.CharField("Ключ в ПК SAUMI", max_length=64, blank=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Объект реестра"
        verbose_name_plural = "Объекты реестра"
        ordering = ["reg_number"]
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "reg_number"], name="property_object_reg_number_uniq"),
        ]
        indexes = [
            models.Index(fields=["subsystem", "subsection", "status"]),
            models.Index(fields=["subsystem", "kind"]),
        ]

    def __str__(self):
        return f"{self.reg_number} {self.name}"

    @property
    def section(self) -> str:
        return self.subsection.split(".")[0]


class PropertyVersion(models.Model):
    """Состояние карточки объекта на интервале [valid_from, valid_to)."""

    object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="versions")
    valid_from = models.DateField("Действует с")
    valid_to = models.DateField("Действует по (не включая)", null=True, blank=True)
    data = models.JSONField("Сведения")
    changed_fields = models.JSONField("Изменённые поля", default=list, blank=True)
    basis = models.ForeignKey(
        PropertyBasisDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Документ-основание",
    )
    note = models.CharField("Комментарий", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Версия объекта"
        verbose_name_plural = "Версии объекта"
        ordering = ["object", "valid_from", "pk"]
        indexes = [models.Index(fields=["object", "valid_from"])]


class PropertyValue(models.Model):
    class Kind(models.TextChoices):
        BALANCE = "balance", "Балансовая стоимость"
        RESIDUAL = "residual", "Остаточная стоимость"
        CADASTRAL = "cadastral", "Кадастровая стоимость"
        MARKET = "market", "Рыночная стоимость"

    object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="values")
    kind = models.CharField("Вид стоимости", max_length=16, choices=Kind.choices)
    amount = models.DecimalField("Сумма, руб.", max_digits=18, decimal_places=2)
    date = models.DateField("Дата определения")
    depreciation = models.DecimalField("Амортизация (износ), руб.", max_digits=18, decimal_places=2, null=True, blank=True)
    basis = models.ForeignKey(PropertyBasisDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Стоимость"
        verbose_name_plural = "Стоимость"
        ordering = ["object", "kind", "-date"]


class PropertyLink(models.Model):
    class Kind(models.TextChoices):
        LAND_UNDER = "land_under", "Расположен на земельном участке"
        INCLUDES = "includes", "Входит в состав комплекса"
        RELATED = "related", "Связанный объект"

    from_object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="links_out")
    to_object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="links_in")
    kind = models.CharField("Вид связи", max_length=16, choices=Kind.choices, default=Kind.LAND_UNDER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Связь объектов"
        verbose_name_plural = "Связи объектов"
        constraints = [
            models.UniqueConstraint(fields=["from_object", "to_object", "kind"], name="property_link_uniq"),
        ]


class _Period(models.Model):
    date_from = models.DateField("Дата начала")
    date_to = models.DateField("Дата окончания", null=True, blank=True)
    basis = models.ForeignKey(
        PropertyBasisDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Документ-основание",
    )
    termination_basis = models.ForeignKey(
        PropertyBasisDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Основание прекращения",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True

    def active_on(self, day) -> bool:
        return self.date_from <= day and (self.date_to is None or day < self.date_to)


class PropertyRight(_Period):
    class Kind(models.TextChoices):
        OWNERSHIP = "ownership", "Собственность муниципального образования"
        OPERATIVE = "operative", "Оперативное управление"
        ECONOMIC = "economic", "Хозяйственное ведение"
        PERMANENT_USE = "permanent_use", "Постоянное (бессрочное) пользование"
        COMMON_SHARE = "common_share", "Общая долевая собственность"

    object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="rights")
    kind = models.CharField("Вид права", max_length=16, choices=Kind.choices)
    holder = models.ForeignKey(PropertySubject, on_delete=models.PROTECT, related_name="rights", verbose_name="Правообладатель")
    share = models.CharField("Размер доли", max_length=32, blank=True)
    egrn_number = models.CharField("Номер регистрации в ЕГРН", max_length=64, blank=True)
    egrn_date = models.DateField("Дата регистрации в ЕГРН", null=True, blank=True)

    class Meta:
        verbose_name = "Право"
        verbose_name_plural = "Права"
        ordering = ["object", "-date_from"]


class PropertyEncumbrance(_Period):
    class Kind(models.TextChoices):
        LEASE = "lease", "Аренда"
        FREE_USE = "free_use", "Безвозмездное пользование"
        SERVITUDE = "servitude", "Сервитут"
        PLEDGE = "pledge", "Залог"
        ARREST = "arrest", "Арест"
        TRUST = "trust", "Доверительное управление"
        CONCESSION = "concession", "Концессионное соглашение"
        OTHER = "other", "Иное ограничение"

    object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="encumbrances")
    kind = models.CharField("Вид ограничения (обременения)", max_length=16, choices=Kind.choices)
    beneficiary = models.ForeignKey(
        PropertySubject, null=True, blank=True, on_delete=models.PROTECT, related_name="encumbrances",
        verbose_name="Лицо, в пользу которого установлено",
    )
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    contract_number = models.CharField("Номер договора", max_length=128, blank=True)
    egrn_number = models.CharField("Номер регистрации в ЕГРН", max_length=64, blank=True)

    class Meta:
        verbose_name = "Ограничение (обременение)"
        verbose_name_plural = "Ограничения (обременения)"
        ordering = ["object", "-date_from"]


class PropertyLegalState(_Period):
    class Kind(models.TextChoices):
        SMP_LIST = "smp_list", "Перечень имущества для поддержки МСП"
        PRIVATIZATION_PLAN = "privatization_plan", "Прогнозный план приватизации"
        WRITE_OFF = "write_off", "Подлежит списанию"
        LARGE_FAMILIES = "large_families", "Предоставление многодетным семьям"
        UNUSED = "unused", "Неиспользуемое имущество"
        EMERGENCY = "emergency", "Аварийное"
        OTHER = "other", "Иное"

    object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="legal_states")
    kind = models.CharField("Правовое состояние", max_length=24, choices=Kind.choices)
    note = models.CharField("Комментарий", max_length=512, blank=True)

    class Meta:
        verbose_name = "Правовое состояние"
        verbose_name_plural = "Правовые состояния"
        ordering = ["object", "-date_from"]


class PropertyDisposal(models.Model):
    class Kind(models.TextChoices):
        PRIVATIZATION = "privatization", "Приватизация"
        SALE = "sale", "Продажа"
        WRITE_OFF = "write_off", "Списание"
        TRANSFER = "transfer", "Передача в иную собственность"
        DEMOLITION = "demolition", "Снос (прекращение существования)"
        MERGE = "merge", "Преобразование (объединение, раздел)"
        ERROR = "error", "Ошибочное включение"

    object = models.OneToOneField(PropertyObject, on_delete=models.CASCADE, related_name="disposal")
    kind = models.CharField("Основание выбытия", max_length=16, choices=Kind.choices)
    date = models.DateField("Дата выбытия")
    basis = models.ForeignKey(PropertyBasisDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField("Комментарий", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Выбытие объекта"
        verbose_name_plural = "Выбытие объектов"


class PropertyAttachment(models.Model):
    class Kind(models.TextChoices):
        SCAN = "scan", "Скан документа"
        PHOTO = "photo", "Фото"
        TECH_PASSPORT = "tech_passport", "Технический паспорт"
        PLAN = "plan", "План, схема"
        OTHER = "other", "Иное"

    object = models.ForeignKey(PropertyObject, on_delete=models.CASCADE, related_name="attachments")
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices, default=Kind.SCAN)
    document = models.ForeignKey("DocumentFile", on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Файл объекта"
        verbose_name_plural = "Файлы объекта"
        ordering = ["object", "-created_at"]


class PropertyCounter(models.Model):
    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=32)
    value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["subsystem", "key"], name="property_counter_uniq")]


class PropertyExtract(models.Model):
    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_extracts")
    number = models.CharField("Номер выписки", max_length=32)
    issued_at = models.DateTimeField("Дата выдачи", auto_now_add=True)
    on_date = models.DateField("Сведения на дату")
    items = models.ManyToManyField(PropertyObject, related_name="extracts", verbose_name="Объекты")
    recipient = models.CharField("Кому выдана", max_length=512, blank=True)
    purpose = models.CharField("Цель запроса", max_length=512, blank=True)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "Выписка из реестра"
        verbose_name_plural = "Выписки из реестра"
        ordering = ["-issued_at"]
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "number"], name="property_extract_number_uniq"),
        ]


class PropertySubjectVersion(models.Model):
    """Прежние реквизиты субъекта, действовавшие до valid_to."""

    subject = models.ForeignKey(PropertySubject, on_delete=models.CASCADE, related_name="versions")
    valid_to = models.DateField("Действовали по (не включая)")
    data = models.JSONField("Прежние реквизиты")
    changed_fields = models.JSONField("Изменённые поля", default=list)
    note = models.CharField("Основание изменения", max_length=512, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Прежние реквизиты субъекта"
        verbose_name_plural = "История реквизитов субъектов"
        ordering = ["subject", "-valid_to", "-pk"]


class PropertyImportBatch(models.Model):
    class Status(models.TextChoices):
        PREVIEW = "preview", "Предпросмотр"
        APPLIED = "applied", "Загружен"
        CANCELLED = "cancelled", "Отменён"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_imports")
    file_name = models.CharField("Файл", max_length=255)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.PREVIEW)
    rows = models.JSONField("Строки с результатами проверки", default=list)
    total = models.PositiveIntegerField("Строк в файле", default=0)
    valid = models.PositiveIntegerField("Строк без ошибок", default=0)
    applied = models.PositiveIntegerField("Загружено объектов", default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Импорт объектов из XLSX"
        verbose_name_plural = "Импорт объектов из XLSX"
        ordering = ["-created_at"]


class PropertyPrevRecordCase(models.Model):
    """Выявление правообладателя ранее учтённого объекта (ст. 69.1 218-ФЗ, 518-ФЗ)."""

    class Stage(models.TextChoices):
        IDENTIFIED = "identified", "Объект выявлен"
        REQUESTS = "requests", "Запросы направлены"
        DRAFT = "draft", "Проект решения размещён, лицо уведомлено"
        DECISION = "decision", "Решение принято"
        ROSREESTR = "rosreestr", "Направлено в Росреестр"
        CLOSED = "closed", "Закрыто"

    class Result(models.TextChoices):
        NONE = "", "—"
        HOLDER = "holder", "Правообладатель выявлен, права внесены в ЕГРН"
        CEASED = "ceased", "Объект прекратил существование"
        OBJECTION = "objection", "Поступили возражения"
        NOT_FOUND = "not_found", "Правообладатель не установлен"

    class ObjectKind(models.TextChoices):
        LAND = "land", "Земельный участок"
        BUILDING = "building", "Здание"
        STRUCTURE = "structure", "Сооружение"
        UNFINISHED = "unfinished", "Объект незавершённого строительства"
        PREMISE = "premise", "Помещение"
        PARKING = "parking", "Машино-место"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_prev_cases")
    number = models.CharField("Номер дела", max_length=32)
    stage = models.CharField("Этап", max_length=16, choices=Stage.choices, default=Stage.IDENTIFIED)
    result = models.CharField("Результат", max_length=16, choices=Result.choices, blank=True)
    cadastral_number = models.CharField("Кадастровый номер", max_length=64, db_index=True)
    object_kind = models.CharField("Вид объекта", max_length=16, choices=ObjectKind.choices, default=ObjectKind.LAND)
    address = models.CharField("Адрес (местоположение)", max_length=1024, blank=True)
    area = models.DecimalField("Площадь, кв. м", max_digits=14, decimal_places=2, null=True, blank=True)
    candidate = models.ForeignKey(
        PropertySubject, null=True, blank=True, on_delete=models.SET_NULL, related_name="prev_record_cases",
        verbose_name="Предполагаемый правообладатель",
    )
    right_kind = models.CharField("Вид права", max_length=255, blank=True)
    right_document = models.CharField("Документ, подтверждающий ранее возникшее право", max_length=512, blank=True)
    identified_at = models.DateField("Дата выявления")
    requests_sent_at = models.DateField("Запросы направлены", null=True, blank=True)
    notice_sent_at = models.DateField("Проект решения размещён, уведомление направлено", null=True, blank=True)
    objection_deadline = models.DateField("Срок для возражений", null=True, blank=True)
    inspection_act_date = models.DateField("Дата акта осмотра", null=True, blank=True)
    decision_number = models.CharField("Номер решения", max_length=64, blank=True)
    decision_date = models.DateField("Дата решения", null=True, blank=True)
    rosreestr_sent_at = models.DateField("Направлено в Росреестр", null=True, blank=True)
    closed_at = models.DateField("Дата закрытия", null=True, blank=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Исполнитель",
    )
    notes = models.TextField("Примечание", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Дело о ранее учтённом объекте"
        verbose_name_plural = "Ранее учтённые объекты (518-ФЗ)"
        ordering = ["-identified_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "number"], name="property_prev_case_number_uniq"),
        ]

    def __str__(self):
        return f"{self.number} {self.cadastral_number}"


class PropertyPrevRecordEvent(models.Model):
    case = models.ForeignKey(PropertyPrevRecordCase, on_delete=models.CASCADE, related_name="events")
    stage = models.CharField("Этап", max_length=16, choices=PropertyPrevRecordCase.Stage.choices)
    date = models.DateField("Дата")
    note = models.CharField("Комментарий", max_length=512, blank=True)
    document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Событие по делу 518-ФЗ"
        verbose_name_plural = "События по делам 518-ФЗ"
        ordering = ["case", "-date", "-pk"]


class PropertyObjectPoint(models.Model):
    class Source(models.TextChoices):
        GEOCODER = "geocoder", "Геокодер по адресу"
        INSPECTION = "inspection", "Обследование на месте"
        MANUAL = "manual", "Указана вручную"
        IMPORT = "import", "Перенос данных"

    object = models.OneToOneField(PropertyObject, on_delete=models.CASCADE, related_name="point")
    lat = models.DecimalField("Широта", max_digits=9, decimal_places=6)
    lng = models.DecimalField("Долгота", max_digits=9, decimal_places=6)
    source = models.CharField("Источник", max_length=16, choices=Source.choices, default=Source.GEOCODER)
    precision = models.CharField("Точность геокодера", max_length=16, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Точка объекта на карте"
        verbose_name_plural = "Точки объектов на карте"


class PropertyObjectContour(models.Model):
    """Границы объекта на карте (GeoJSON Polygon/MultiPolygon, EPSG:4326). Точка объекта хранится отдельно."""

    class Source(models.TextChoices):
        DRAWN = "drawn", "Нарисован на карте"
        FILE = "file", "Загружен из файла GeoJSON"
        NSPD = "nspd", "НСПД (сведения ЕГРН)"
        INSPECTION = "inspection", "Обследование на месте"
        IMPORT = "import", "Перенос данных"

    object = models.OneToOneField(PropertyObject, on_delete=models.CASCADE, related_name="contour")
    geometry = models.JSONField("Геометрия GeoJSON")
    source = models.CharField("Источник", max_length=16, choices=Source.choices, default=Source.DRAWN)
    area_m2 = models.DecimalField("Площадь по контуру, кв. м", max_digits=14, decimal_places=1)
    length_m = models.DecimalField("Длина трассы, м", max_digits=12, decimal_places=1, default=0)
    center_lat = models.FloatField("Широта внутренней точки")
    center_lng = models.FloatField("Долгота внутренней точки")
    min_lat = models.FloatField(db_index=True)
    min_lng = models.FloatField(db_index=True)
    max_lat = models.FloatField(db_index=True)
    max_lng = models.FloatField(db_index=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Контур объекта на карте"
        verbose_name_plural = "Контуры объектов на карте"

class PropertyGeoZone(models.Model):
    """Зона с особыми условиями использования территории: пересечение с контуром объекта даёт замечание."""

    class Kind(models.TextChoices):
        ZOUIT = "zouit", "Зона с особыми условиями использования территории"
        PROTECTED = "protected", "Охранная зона инженерных сетей"
        FLOOD = "flood", "Зона затопления, подтопления"
        HERITAGE = "heritage", "Зона охраны объекта культурного наследия"
        OTHER = "other", "Иная зона"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_geo_zones")
    kind = models.CharField("Вид зоны", max_length=16, choices=Kind.choices, default=Kind.ZOUIT)
    name = models.CharField("Наименование", max_length=255)
    basis = models.CharField("Основание", max_length=255, blank=True)
    geometry = models.JSONField("Геометрия GeoJSON")
    area_m2 = models.DecimalField("Площадь, кв. м", max_digits=16, decimal_places=1)
    min_lat = models.FloatField(db_index=True)
    min_lng = models.FloatField(db_index=True)
    max_lat = models.FloatField(db_index=True)
    max_lng = models.FloatField(db_index=True)
    is_active = models.BooleanField("Действует", default=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Зона с особыми условиями"
        verbose_name_plural = "Зоны с особыми условиями"
        ordering = ("name", "pk")

"""P16. Обращения и муниципальные услуги (в т.ч. с ЕПГУ); P17. Доступ арендаторов к кабинету."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class PropertyAppeal(models.Model):
    class Channel(models.TextChoices):
        PAPER = "paper", "Почта, личный приём"
        EMAIL = "email", "Электронная почта"
        EPGU = "epgu", "ЕПГУ (Госуслуги)"
        MFC = "mfc", "МФЦ"
        CABINET = "cabinet", "Кабинет арендатора"
        SED = "sed", "СЭД администрации"

    class Kind(models.TextChoices):
        RIGHTS_INFO = "rights_info", "Запрос сведений о правах на имущество"
        EXTRACT = "extract", "Услуга: выписка из реестра муниципального имущества"
        LEASE = "lease", "Услуга: предоставление имущества в аренду без торгов"
        LAND = "land", "Услуга: предоставление земельного участка без торгов"
        SCHEME = "scheme", "Услуга: утверждение схемы расположения ЗУ"
        PRELIMINARY = "preliminary", "Услуга: предварительное согласование предоставления ЗУ"
        BUYOUT = "buyout", "Заявление о выкупе арендуемого имущества (159-ФЗ)"
        AGRI_NOTICE = "agri_notice", "Извещение о продаже ЗУ сельхозназначения (101-ФЗ)"
        TENANT = "tenant", "Обращение арендатора"
        COMPLAINT = "complaint", "Обращение гражданина (59-ФЗ)"
        OTHER = "other", "Иное"

    class Status(models.TextChoices):
        REGISTERED = "registered", "Зарегистрировано"
        IN_WORK = "in_work", "На рассмотрении"
        SUSPENDED = "suspended", "Приостановлено"
        ANSWERED = "answered", "Дан ответ"
        REFUSED = "refused", "Отказано"
        WITHDRAWN = "withdrawn", "Отозвано заявителем"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_appeals")
    number = models.CharField("Регистрационный номер", max_length=32)
    channel = models.CharField("Канал поступления", max_length=16, choices=Channel.choices, default=Channel.PAPER)
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices)
    applicant = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                  verbose_name="Заявитель (субъект)")
    applicant_name = models.CharField("Заявитель", max_length=512, blank=True)
    applicant_contact = models.CharField("Контакты заявителя", max_length=255, blank=True)
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL, related_name="appeals",
                               verbose_name="Объект реестра")
    cadastral_number = models.CharField("Кадастровый номер", max_length=64, blank=True)
    contract = models.ForeignKey("LeaseContract", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Договор")
    summary = models.TextField("Содержание")
    received_at = models.DateField("Дата поступления")
    deadline = models.DateField("Срок ответа")
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.REGISTERED)
    epgu_number = models.CharField("Номер заявления ЕПГУ", max_length=32, blank=True)
    epgu_status = models.CharField("Статус на ЕПГУ", max_length=64, blank=True)
    suspended_until = models.DateField("Приостановлено до", null=True, blank=True)
    answer = models.TextField("Ответ", blank=True)
    answered_at = models.DateField("Дата ответа", null=True, blank=True)
    answer_document = models.ForeignKey("DocumentFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    extract = models.ForeignKey("PropertyExtract", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decision = models.ForeignKey("PropertyDecision", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Исполнитель")
    author_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="Подано пользователем кабинета")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-received_at", "-pk")
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="prop_appeal_number_uniq")]
        indexes = [models.Index(fields=["subsystem", "status", "deadline"], name="prop_appeal_deadline_idx")]
        verbose_name = "Обращение"
        verbose_name_plural = "Обращения"

    def __str__(self):
        return f"{self.number} — {self.get_kind_display()}"

    @property
    def applicant_display(self) -> str:
        return str(self.applicant) if self.applicant_id else self.applicant_name

    @property
    def is_overdue(self) -> bool:
        open_statuses = (self.Status.REGISTERED, self.Status.IN_WORK, self.Status.SUSPENDED)
        return self.status in open_statuses and self.deadline < timezone.localdate()


class TenantAccess(models.Model):
    """Доступ пользователя кабинета арендатора к договорам субъекта: подтверждает департамент."""

    class Status(models.TextChoices):
        PENDING = "pending", "На проверке"
        ACTIVE = "active", "Действует"
        REVOKED = "revoked", "Отозван"
        REJECTED = "rejected", "Отклонён"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tenant_accesses")
    subject = models.ForeignKey("PropertySubject", on_delete=models.CASCADE, related_name="tenant_accesses",
                                verbose_name="Арендатор")
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.PENDING)
    via_esia = models.BooleanField("Вход через ЕСИА", default=False)
    evidence = models.CharField("Подтверждение (номер договора)", max_length=255, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField("Комментарий", max_length=512, blank=True)

    class Meta:
        ordering = ("-requested_at",)
        constraints = [models.UniqueConstraint(fields=["user", "subject"], name="prop_tenant_access_uniq")]
        verbose_name = "Доступ арендатора"
        verbose_name_plural = "Доступы арендаторов"

    def __str__(self):
        return f"{self.user} → {self.subject}"

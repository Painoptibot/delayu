"""Внешние интеграции (P10): обмен через СМЭВ (ЕГРН, ЕГРЮЛ/ЕГРИП, ГИС ГМП) и справочник ГАР."""

from django.conf import settings
from django.db import models
from django.utils import timezone

__all__ = [
    "GarImport",
    "GarObject",
    "PropertyExchange",
    "PropertyIntegrationSettings",
]


class PropertyIntegrationSettings(models.Model):
    """Подключение к СМЭВ и ГИС ГМП — одна запись на подсистему."""

    class Transport(models.TextChoices):
        EMULATOR = "emulator", "Эмулятор (отладка, демонстрация)"
        FILES = "files", "Адаптер СМЭВ: обмен через каталоги"
        HTTP = "http", "Адаптер СМЭВ: HTTP-интерфейс"

    subsystem = models.OneToOneField("Subsystem", on_delete=models.CASCADE, related_name="property_integration_settings")
    transport = models.CharField("Транспорт СМЭВ", max_length=16, choices=Transport.choices, default=Transport.EMULATOR)
    mnemonic = models.CharField("Мнемоника ИС в СМЭВ", max_length=64, blank=True,
                                help_text="Присваивается при регистрации информационной системы в СМЭВ")
    test_mode = models.BooleanField("Тестовая среда СМЭВ", default=True)
    adapter_url = models.URLField("Адрес адаптера СМЭВ", blank=True, help_text="Для HTTP-интерфейса")
    adapter_dir = models.CharField("Каталог обмена адаптера", max_length=512, blank=True,
                                   help_text="Для обмена через каталоги: в нём подкаталоги out и in")
    urn = models.CharField("УРН участника ГИС ГМП", max_length=6, blank=True,
                           help_text="6 знаков, присваивается Казначейством при регистрации администратора начислений")
    gisgmp_kbk = models.CharField("КБК по умолчанию для начислений", max_length=20, blank=True)
    gisgmp_auto_payments = models.BooleanField("Ежедневно запрашивать платежи ГИС ГМП", default=False)
    gar_region = models.CharField("Регион ГАР", max_length=2, default="23")

    class Meta:
        verbose_name = "Настройки интеграций"
        verbose_name_plural = "Настройки интеграций"

    def __str__(self):
        return f"Интеграции: {self.subsystem}"


class PropertyExchange(models.Model):
    """Запрос во внешнюю систему и ответ на него; журнал обмена."""

    class Service(models.TextChoices):
        EGRN = "egrn", "Росреестр: выписка из ЕГРН"
        EGRUL = "egrul", "ФНС: выписка из ЕГРЮЛ / ЕГРИП"
        GISGMP_CHARGES = "gisgmp_charges", "ГИС ГМП: передача начислений"
        GISGMP_PAYMENTS = "gisgmp_payments", "ГИС ГМП: запрос платежей"
        MVD_PASSPORT = "mvd_passport", "МВД: действительность паспорта"
        ZAGS_DEATH = "zags_death", "ЕГР ЗАГС: сведения о смерти"
        SFR_SNILS = "sfr_snils", "СФР: СНИЛС по данным лица"
        EGRN_RIGHTS = "egrn_rights", "Росреестр (витрина): права лица на объекты"
        GOSPOCHTA = "gospochta", "Госпочта: электронное заказное письмо"

    class Status(models.TextChoices):
        SENT = "sent", "Отправлен, ждёт ответа"
        ANSWERED = "answered", "Получен ответ"
        APPLIED = "applied", "Сведения внесены"
        REJECTED = "rejected", "Отказ"
        ERROR = "error", "Ошибка"

    WAITING = ("sent",)

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_exchanges")
    service = models.CharField("Сервис", max_length=24, choices=Service.choices)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.SENT)
    key = models.CharField("Ключ запроса", max_length=64, blank=True, db_index=True,
                           help_text="Кадастровый номер, ИНН, период")
    object = models.ForeignKey("PropertyObject", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="exchanges", verbose_name="Объект")
    subject = models.ForeignKey("PropertySubject", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="exchanges", verbose_name="Субъект")
    accruals = models.ManyToManyField("PropertyAccrual", blank=True, related_name="exchanges", verbose_name="Начисления")
    message_id = models.CharField("Идентификатор сообщения", max_length=36, unique=True)
    transport = models.CharField("Транспорт", max_length=16)
    request_xml = models.TextField("Запрос")
    response_xml = models.TextField("Ответ", blank=True)
    result = models.JSONField("Разобранный ответ", default=dict, blank=True)
    diff = models.JSONField("Расхождения с карточкой", default=list, blank=True)
    error = models.TextField("Ошибка", blank=True)
    attempts = models.PositiveSmallIntegerField("Попыток отправки", default=1)
    basis = models.ForeignKey("PropertyBasisDocument", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                              verbose_name="Документ-основание")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField("Ответ получен", null=True, blank=True)
    applied_at = models.DateTimeField("Сведения внесены", null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "Обмен с внешней системой"
        verbose_name_plural = "Журнал обмена с внешними системами"
        indexes = [models.Index(fields=["subsystem", "service", "status"])]

    def __str__(self):
        return f"{self.get_service_display()} {self.key} от {timezone.localtime(self.created_at):%d.%m.%Y %H:%M}"


class GarImport(models.Model):
    """Загрузка выгрузки ГАР ФИАС (ФНС) по региону."""

    region = models.CharField("Регион", max_length=2)
    file_name = models.CharField("Файл", max_length=255)
    version = models.CharField("Версия выгрузки", max_length=32, blank=True)
    created = models.PositiveIntegerField("Добавлено", default=0)
    updated = models.PositiveIntegerField("Обновлено", default=0)
    deactivated = models.PositiveIntegerField("Стали неактуальными", default=0)
    protocol = models.TextField("Протокол", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Загрузка ГАР"
        verbose_name_plural = "Загрузки ГАР"

    def __str__(self):
        return f"ГАР {self.region} {self.version or self.file_name} от {timezone.localtime(self.created_at):%d.%m.%Y}"


class GarObject(models.Model):
    """Адресный объект или здание ГАР с готовой строкой полного адреса."""

    class Kind(models.TextChoices):
        ADDR = "addr", "Адресный объект"
        HOUSE = "house", "Здание (строение)"
        STEAD = "stead", "Земельный участок"

    region = models.CharField("Регион", max_length=2, db_index=True)
    kind = models.CharField("Вид", max_length=8, choices=Kind.choices)
    objectid = models.BigIntegerField("OBJECTID", unique=True)
    guid = models.CharField("GUID", max_length=36, db_index=True)
    parent_objectid = models.BigIntegerField("Родитель", null=True, blank=True, db_index=True)
    level = models.PositiveSmallIntegerField("Уровень", default=0)
    name = models.CharField("Наименование", max_length=255)
    type_name = models.CharField("Тип", max_length=64, blank=True)
    full_address = models.CharField("Полный адрес", max_length=1024)
    search = models.CharField("Ключ поиска", max_length=1024, db_index=True)
    is_active = models.BooleanField("Актуален", default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Объект ГАР"
        verbose_name_plural = "Объекты ГАР"
        ordering = ["full_address"]

    def __str__(self):
        return self.full_address

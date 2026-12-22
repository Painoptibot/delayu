from django.conf import settings
from django.db import models


class ModuleCatalog(models.Model):
    """Каталог функциональных модулей M01–M87+."""

    class Group(models.TextChoices):
        CORE = "core", "Ядро"
        WORKPLACE = "workplace", "Рабочее место"
        ANALYTICS = "analytics", "Аналитика"
        CASES = "cases", "Дела и реестры"
        DOCS = "docs", "Документооборот"
        BPM = "bpm", "Бизнес-процессы"
        COMMS = "comms", "Коммуникации"
        INTEGRATION = "integration", "Интеграции"
        ARCHIVE = "archive", "Архив"
        AI = "ai", "ИИ"
        INFRA = "infra", "Инфраструктура"
        NSI = "nsi", "НСИ и операции"
        OPS = "ops", "Эксплуатация"
        UX = "ux", "UX и лицензии"

    code = models.CharField("Код", max_length=8, unique=True, db_index=True)
    name = models.CharField("Наименование", max_length=255)
    description = models.TextField("Описание", blank=True)
    group = models.CharField("Группа", max_length=32, choices=Group.choices, default=Group.CORE)
    is_core = models.BooleanField("Ядро", default=False)
    sort_order = models.PositiveSmallIntegerField("Порядок", default=0)
    is_active = models.BooleanField("В каталоге", default=True)

    class Meta:
        verbose_name = "Модуль каталога"
        verbose_name_plural = "Каталог модулей"
        ordering = ["sort_order", "code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class Subsystem(models.Model):
    """Конфигурация платформы для контура заказчика (M01)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        ACTIVE = "active", "Действует"
        ARCHIVED = "archived", "Архив"

    code = models.SlugField("Код", max_length=64, unique=True)
    name = models.CharField("Наименование", max_length=255)
    description = models.TextField("Описание", blank=True)
    status = models.CharField(
        "Статус", max_length=16, choices=Status.choices, default=Status.DRAFT
    )
    primary_color = models.CharField("Цвет бренда", max_length=16, blank=True, default="#666cff")
    industry_template = models.CharField(
        "Шаблон отрасли",
        max_length=32,
        default="generic",
        choices=[
            ("generic", "Универсальная"),
            ("municipal", "Муниципалитет"),
            ("agency", "Ведомство"),
            ("holding", "Холдинг"),
            ("uzhv", "АИС УЖВ"),
            ("fuel", "Топливный пропуск"),
            ("invest", "Инвестконтур"),
            ("service", "Сервисный контур"),
            ("property", "АИС Имущество"),
            ("arch", "Архитектура края"),
        ],
    )
    public_subdomain = models.SlugField(
        "Поддомен публичного портала",
        max_length=64,
        blank=True,
        help_text="Например novorossiysk → novorossiysk.delau.tech",
    )
    config_version = models.CharField("Версия конфигурации", max_length=32, blank=True)
    menu_layout = models.JSONField("Меню (конструктор)", default=list, blank=True)
    correspondence_workflow = models.JSONField("Маршрут СЭД", default=dict, blank=True)
    studio_draft = models.JSONField("Черновик Студии", default=dict, blank=True)
    studio_has_draft = models.BooleanField("Есть неопубликованные изменения", default=False)
    studio_setup_state = models.JSONField(
        "Мастер настройки Студии",
        default=dict,
        blank=True,
        help_text="Прогресс мастера первичной настройки Студии",
    )
    published_at = models.DateTimeField("Опубликовано", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Подсистема"
        verbose_name_plural = "Подсистемы"
        ordering = ["name"]

    def __str__(self):
        return self.name


class SubsystemModule(models.Model):
    """Матрица: модуль включён в подсистему."""

    subsystem = models.ForeignKey(
        Subsystem, on_delete=models.CASCADE, related_name="module_links"
    )
    module = models.ForeignKey(
        ModuleCatalog, on_delete=models.CASCADE, related_name="subsystem_links"
    )
    enabled = models.BooleanField("Включён", default=True)

    class Meta:
        verbose_name = "Модуль подсистемы"
        verbose_name_plural = "Модули подсистемы"
        unique_together = [("subsystem", "module")]

    def __str__(self):
        return f"{self.subsystem.code}: {self.module.code}"


class Organization(models.Model):
    """Организация в контуре подсистемы."""

    subsystem = models.ForeignKey(
        Subsystem, on_delete=models.CASCADE, related_name="organizations"
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
    )
    code = models.CharField("Код", max_length=64)
    name = models.CharField("Наименование", max_length=255)
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        verbose_name = "Организация"
        verbose_name_plural = "Организации"
        unique_together = [("subsystem", "code")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Role(models.Model):
    """Роль в подсистеме (M02)."""

    subsystem = models.ForeignKey(Subsystem, on_delete=models.CASCADE, related_name="roles")
    code = models.CharField("Код", max_length=64)
    name = models.CharField("Наименование", max_length=128)
    description = models.TextField("Описание", blank=True)
    hide_privatization_contracts = models.BooleanField(
        "Скрывать договоры приватизации",
        default=False,
        help_text=(
            "В реестре договоров и в поле «Вид договора» приватизации не будет. "
            "Журнал «Заявления на приватизацию» остаётся."
        ),
    )
    is_system = models.BooleanField("Системная", default=False)
    is_subsystem_admin = models.BooleanField(
        "Администратор подсистемы",
        default=False,
        help_text="Расширенные права внутри контура подсистемы",
    )
    parent_role = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="child_roles",
        verbose_name="Наследует права от",
    )

    class Meta:
        verbose_name = "Роль"
        verbose_name_plural = "Роли"
        unique_together = [("subsystem", "code")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class RoleModulePermission(models.Model):
    """Матрица: роль × модуль."""

    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="module_permissions")
    module = models.ForeignKey(ModuleCatalog, on_delete=models.CASCADE)
    can_view = models.BooleanField(default=True)
    can_create = models.BooleanField(default=False)
    can_change = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_view_pii = models.BooleanField("Просмотр ПДн", default=False)
    can_export_pii = models.BooleanField("Экспорт ПДн", default=False)
    can_approve = models.BooleanField("Согласование", default=False)
    can_sign = models.BooleanField("Подпись", default=False)
    can_archive = models.BooleanField("Архивирование", default=False)
    can_bulk = models.BooleanField("Массовые операции", default=False)

    class Meta:
        verbose_name = "Право на модуль"
        verbose_name_plural = "Права на модули"
        unique_together = [("role", "module")]


class SubsystemMembership(models.Model):
    """Пользователь в подсистеме: организация + роль."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subsystem_memberships",
    )
    subsystem = models.ForeignKey(
        Subsystem, on_delete=models.CASCADE, related_name="memberships"
    )
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="memberships")
    is_default = models.BooleanField("По умолчанию", default=False)

    class Meta:
        verbose_name = "Членство в подсистеме"
        verbose_name_plural = "Членства в подсистемах"
        unique_together = [("user", "subsystem", "organization", "role")]

    def __str__(self):
        return f"{self.user} @ {self.subsystem.code}"


class BacklogVote(models.Model):
    """Голос сотрудника по пункту доработки АИС УЖВ. Один человек — один выбор на пункт."""

    class Choice(models.TextChoices):
        YES = "yes", "За"
        NO = "no", "Отказ"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="backlog_votes",
    )
    item_code = models.CharField("Пункт", max_length=32)
    choice = models.CharField("Выбор", max_length=8, choices=Choice.choices)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Голос по доработке"
        verbose_name_plural = "Голоса по доработкам"
        constraints = [
            models.UniqueConstraint(fields=["user", "item_code"], name="backlog_vote_user_item"),
        ]

    def __str__(self):
        return f"{self.user_id}:{self.item_code}:{self.choice}"


class ModuleHint(models.Model):
    """Текст всплывающей подсказки раздела. Правится в эксплуатации."""

    code = models.SlugField("Код", max_length=80, unique=True)
    title = models.CharField("Заголовок", max_length=255)
    body = models.TextField("Текст")
    tips = models.TextField("Пункты", blank=True, help_text="Каждый совет с новой строки")
    is_active = models.BooleanField("Показывать", default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Подсказка модуля"
        verbose_name_plural = "Подсказки модулей"
        ordering = ["code"]

    def __str__(self):
        return self.title


from delayu.models_business import *  # noqa: E402, F403
from delayu.models_uzhv import *  # noqa: E402, F403
from delayu.models_fuel import *  # noqa: E402, F403
from delayu.models_fuel_ufo import *  # noqa: E402, F403
from delayu.models_invest import *  # noqa: E402, F403
from delayu.models_service import *  # noqa: E402, F403
from delayu.models_odysseus import *  # noqa: E402, F403
from delayu.models_property import *  # noqa: E402, F403
from delayu.models_property_contracts import *  # noqa: E402, F403
from delayu.models_property_payments import *  # noqa: E402, F403
from delayu.models_property_migration import *  # noqa: E402, F403

from delayu.models_property_claims import *  # noqa: E402, F403
from delayu.models_property_docs import *  # noqa: E402, F403
from delayu.models_property_holder import *  # noqa: E402, F403
from delayu.models_property_reports import *  # noqa: E402, F403
from delayu.models_property_integrations import *  # noqa: E402, F403
from delayu.models_property_casework import *  # noqa: E402, F403
from delayu.models_property_trades import *  # noqa: E402, F403
from delayu.models_property_control import *  # noqa: E402, F403
from delayu.models_property_requests import *  # noqa: E402, F403
from delayu.models_property_budget import *  # noqa: E402, F403
from delayu.models_property_special import *  # noqa: E402, F403
from delayu.models_property_ops import *  # noqa: E402, F403
from delayu.models_property_stock import *  # noqa: E402, F403
from delayu.models_irgig import *  # noqa: E402, F403

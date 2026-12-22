"""Перенос данных из ПК SAUMI (P11): прогоны, замечания, соответствие ключей."""

from django.conf import settings
from django.db import models
from django.utils import timezone

__all__ = ["LegacyIdMap", "MigrationIssue", "MigrationRun"]


class MigrationRun(models.Model):
    class SourceKind(models.TextChoices):
        CSV = "csv", "Каталог CSV (выгрузка таблиц SAUMI)"
        ORACLE = "oracle", "База Oracle SAUMI (чтение по SQL)"

    class Status(models.TextChoices):
        RUNNING = "running", "Выполняется"
        DONE = "done", "Завершён"
        FAILED = "failed", "Ошибка"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="property_migration_runs")
    number = models.PositiveIntegerField("Номер прогона")
    source_kind = models.CharField("Источник", max_length=8, choices=SourceKind.choices)
    source = models.CharField("Расположение источника", max_length=512)
    transition_date = models.DateField("Дата перехода", help_text="На эту дату переносится сальдо расчётов")
    stages_done = models.JSONField("Выполненные этапы", default=list)
    status = models.CharField("Статус", max_length=8, choices=Status.choices, default=Status.RUNNING)
    stats = models.JSONField("Статистика по сущностям", default=dict)
    timings = models.JSONField("Длительность этапов, с", default=dict)
    verify = models.JSONField("Отчёт сверки", default=dict)
    log = models.TextField("Журнал", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-number"]
        verbose_name = "Прогон переноса"
        verbose_name_plural = "Прогоны переноса"
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="property_migration_run_uniq")]

    def __str__(self):
        return f"Прогон № {self.number} от {timezone.localtime(self.started_at):%d.%m.%Y %H:%M}"


class MigrationIssue(models.Model):
    class Level(models.TextChoices):
        ERROR = "error", "Ошибка"
        WARNING = "warning", "Предупреждение"

    run = models.ForeignKey(MigrationRun, on_delete=models.CASCADE, related_name="issues")
    stage = models.CharField("Этап", max_length=16)
    entity = models.CharField("Сущность", max_length=32)
    legacy_id = models.CharField("Ключ SAUMI", max_length=64, blank=True)
    level = models.CharField("Уровень", max_length=8, choices=Level.choices, default=Level.ERROR)
    message = models.CharField("Текст", max_length=1024)
    resolution = models.CharField("Решение", max_length=1024, blank=True)
    resolved = models.BooleanField("Решено", default=False)

    class Meta:
        ordering = ["run", "entity", "pk"]
        verbose_name = "Замечание переноса"
        verbose_name_plural = "Замечания переноса"
        indexes = [models.Index(fields=["run", "level", "entity"])]


class LegacyIdMap(models.Model):
    """Ключ записи SAUMI → запись «ДелаЮ»; хэш исходной строки позволяет пропускать неизменённые записи."""

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    entity = models.CharField("Сущность", max_length=32)
    legacy_id = models.CharField("Ключ SAUMI", max_length=64)
    target_id = models.BigIntegerField("Запись ДелаЮ")
    row_hash = models.CharField(max_length=64, blank=True)
    run = models.ForeignKey(MigrationRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Соответствие ключей SAUMI"
        verbose_name_plural = "Соответствие ключей SAUMI"
        constraints = [
            models.UniqueConstraint(fields=["subsystem", "entity", "legacy_id"], name="property_legacy_map_uniq"),
        ]
        indexes = [models.Index(fields=["subsystem", "entity", "target_id"])]

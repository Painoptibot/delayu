"""Проверка состояния контура «АИС Имущество» для мониторинга: код возврата 1 при проблемах."""

from __future__ import annotations

import shutil
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from delayu.models_property_integrations import PropertyExchange
from delayu.models_property_reports import PropertyReportRun


class Command(BaseCommand):
    help = "Проверка состояния: БД и миграции, обмен со СМЭВ, отчёты по расписанию, место на диске, свежесть резервной копии"

    def add_arguments(self, parser):
        parser.add_argument("--backup-dir", default="", help="Каталог копий backup.sh, например /var/backups/delayu")
        parser.add_argument("--backup-hours", type=int, default=36, help="Допустимый возраст последней копии, ч")
        parser.add_argument("--disk-percent", type=int, default=10, help="Минимум свободного места, %%")
        parser.add_argument("--answer-hours", type=int, default=24, help="Сколько ждать ответа СМЭВ, ч")

    def handle(self, *args, **o):
        self.problems: list[str] = []
        now = timezone.now()
        self.database()
        stuck = PropertyExchange.objects.filter(status=PropertyExchange.Status.SENT,
                                                created_at__lt=now - timedelta(hours=o["answer_hours"])).count()
        self.report(stuck == 0, f"СМЭВ: без ответа дольше {o['answer_hours']} ч — {stuck}")
        errors = PropertyExchange.objects.filter(status=PropertyExchange.Status.ERROR, created_at__gte=now - timedelta(days=1)).count()
        self.report(errors == 0, f"СМЭВ: ошибок отправки за сутки — {errors}")
        failed = PropertyReportRun.objects.filter(status=PropertyReportRun.Status.ERROR,
                                                  created_at__gte=now - timedelta(days=1)).count()
        self.report(failed == 0, f"Отчёты по расписанию: ошибок за сутки — {failed}")
        self.disk(Path(settings.MEDIA_ROOT), o["disk_percent"])
        if o["backup_dir"]:
            self.backup(Path(o["backup_dir"]), o["backup_hours"])
        if self.problems:
            raise CommandError("; ".join(self.problems))
        self.stdout.write(self.style.SUCCESS("Состояние в норме"))

    def report(self, ok: bool, message: str):
        self.stdout.write(f"{'норма' if ok else 'ВНИМАНИЕ'}: {message}")
        if not ok:
            self.problems.append(message)

    def database(self):
        connection = connections[DEFAULT_DB_ALIAS]
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        self.report(not pending, f"БД {connection.settings_dict['NAME']}: неприменённых миграций — {len(pending)}")

    def disk(self, path: Path, minimum: int):
        path.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(path)
        free = usage.free * 100 // usage.total
        self.report(free >= minimum, f"Свободно на диске с файлами {free}% ({usage.free // 2**30} ГБ)")

    def backup(self, root: Path, hours: int):
        dumps = sorted(root.glob("*/*/db.dump"), key=lambda p: p.stat().st_mtime)
        if not dumps:
            self.report(False, f"Резервных копий в {root} нет")
            return
        age = (timezone.now().timestamp() - dumps[-1].stat().st_mtime) / 3600
        self.report(age <= hours, f"Последняя резервная копия {dumps[-1].parent.name}, {age:.0f} ч назад")

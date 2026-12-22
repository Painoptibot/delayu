"""Ежедневная пересборка операционной очереди контура «АИС Имущество»."""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services import property_ops as ops


class Command(BaseCommand):
    help = "Пересобирает операционную очередь (property_ops.refresh_all) для контуров «АИС Имущество»"

    def add_arguments(self, parser):
        parser.add_argument("--subsystem", help="Код контура; по умолчанию — все контуры «АИС Имущество»")
        parser.add_argument("--date", help="Дата контроля (ГГГГ-ММ-ДД), по умолчанию сегодня")

    def handle(self, *args, **options):
        try:
            today = date.fromisoformat(options["date"]) if options["date"] else None
        except ValueError as exc:
            raise CommandError("Дата в формате ГГГГ-ММ-ДД") from exc
        subsystems = Subsystem.objects.filter(industry_template="property")
        if options["subsystem"]:
            subsystems = subsystems.filter(code=options["subsystem"])
            if not subsystems.exists():
                raise CommandError(f"Контур {options['subsystem']} не найден")
        for subsystem in subsystems:
            stats = ops.refresh_all(subsystem, today=today)
            total = sum(v for k, v in stats.items() if isinstance(v, int) and not k.endswith("_error"))
            self.stdout.write(f"{subsystem.code}: пересборка очереди, новых/обновлённых сигналов: {total}")
            errors = [f"{k}={v}" for k, v in stats.items() if k.endswith("_error")]
            if errors:
                self.stdout.write(self.style.WARNING("; ".join(errors)))
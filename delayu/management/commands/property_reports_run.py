"""Формирование регламентных отчётов «АИС Имущество», срок которых наступил. Запуск планировщиком раз в час."""

from django.core.management.base import BaseCommand

from delayu.services.property_report_schedule import run_due


class Command(BaseCommand):
    help = "Формирует и рассылает регламентные отчёты контура «АИС Имущество», срок которых наступил"

    def handle(self, *args, **options):
        runs = run_due()
        failed = [r for r in runs if r.status != r.Status.OK]
        self.stdout.write(f"Сформировано отчётов: {len(runs) - len(failed)}, с ошибкой: {len(failed)}")
        for r in failed:
            self.stdout.write(f"  {r.subscription.name}: {r.message}")

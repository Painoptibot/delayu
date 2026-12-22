"""Регламент всех действующих контуров."""
from django.core.management.base import BaseCommand

from delayu.services.contour_schedule import run_all


class Command(BaseCommand):
    help = "Просрочки, хранение и окончание лицензий без открытия экрана"

    def handle(self, *args, **options):
        rows = run_all()
        for row in rows:
            self.stdout.write(
                f"{row['code']}: задачи {row['overdue_notified']}, "
                f"хранение {row['retention_expired']}, лицензии {row['license_warnings']}"
            )
        self.stdout.write(self.style.SUCCESS(f"Контуров: {len(rows)}"))

"""Короткий прогон перед передачей контура."""
from django.core.management.base import BaseCommand

from delayu.services.contour_acceptance import acceptance_checks


class Command(BaseCommand):
    help = "Проверить коды контуров, меню, вход и допуск по лицензии"

    def handle(self, *args, **options):
        failed = 0
        for row in acceptance_checks():
            mark = "OK" if row["ok"] else "FAIL"
            self.stdout.write(f"{mark}  {row['name']}: {row['detail']}")
            if not row["ok"]:
                failed += 1
        if failed:
            self.stderr.write(self.style.ERROR(f"Не пройдено проверок: {failed}"))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS("Контуры готовы к передаче конфигурации."))

"""Поставить контур из пакета на текущую базу."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from delayu.services.contour_install import install_contour


class Command(BaseCommand):
    help = "Пустая постановка: пакет конфигурации, администратор и одно место лицензии"

    def add_arguments(self, parser):
        parser.add_argument("--package", required=True, help="JSON пакета контура")
        parser.add_argument("--admin", required=True, help="Логин первого администратора")
        parser.add_argument("--password", required=True)

    def handle(self, *args, **options):
        path = Path(options["package"])
        if not path.is_file():
            raise CommandError("Файл пакета не найден.")
        package = json.loads(path.read_text(encoding="utf-8"))
        try:
            result = install_contour(
                package=package,
                username=options["admin"],
                password=options["password"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Контур {result['subsystem'].code}, лицензия {result['license'].number}, "
                f"администратор {result['user'].username}"
            )
        )

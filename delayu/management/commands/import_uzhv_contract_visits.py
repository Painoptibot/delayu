from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from delayu.services.uzhv_contract_visits import import_contract_visits


class Command(BaseCommand):
    help = "Загружает журнал обращений за договором из Excel заказчика"

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **options):
        path = Path(options["path"])
        if not path.is_file():
            raise CommandError(f"Файл не найден: {path}")
        stats = import_contract_visits(path)
        parts = [f"{name}: {count}" for name, count in stats["sheets"].items()]
        self.stdout.write(self.style.SUCCESS(
            f"Создано {stats['created']}, обновлено {stats['updated']}. " + "; ".join(parts)
        ))

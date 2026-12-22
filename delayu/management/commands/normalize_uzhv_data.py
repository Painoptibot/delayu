from django.core.management.base import BaseCommand

from delayu.services.uzhv_normalize import normalize_loaded_data


class Command(BaseCommand):
    help = "Приводит загруженные данные УЖВ к одной форме имён и адресов."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        stats = normalize_loaded_data(apply=not options["dry_run"])
        for key, value in stats.items():
            self.stdout.write(f"{key}: {value}")

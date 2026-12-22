from datetime import date

from django.core.management.base import BaseCommand

from delayu.services.property_saumi_synth import generate


class Command(BaseCommand):
    help = "Синтетическая выгрузка таблиц SAUMI (CSV, cp1251) для отладки и замеров переноса"

    def add_arguments(self, parser):
        parser.add_argument("out", help="Каталог для выгрузки")
        parser.add_argument("--objects", type=int, default=2000)
        parser.add_argument("--seed", type=int, default=1)
        parser.add_argument("--defects", action="store_true", help="Добавить строки с ошибками для проверки протокола")
        parser.add_argument("--transition", type=date.fromisoformat, default=date(2027, 1, 1))

    def handle(self, *args, **options):
        counts = generate(options["out"], objects=options["objects"], seed=options["seed"], defects=options["defects"],
                          transition=options["transition"])
        for name, n in counts.items():
            self.stdout.write(f"{name}: {n}")

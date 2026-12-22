"""Нормализация адресов перечня непригодных и постановка домов на карту."""
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services.uzhv_unfit_normalize import geocode_unfit_houses, normalize_unfit_houses


class Command(BaseCommand):
    help = "Приводит непригодные помещения к адресам жилфонда и геокодирует дома"

    def add_arguments(self, parser):
        parser.add_argument("--no-geocode", action="store_true")

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if subsystem is None:
            raise CommandError("Подсистема uzhv не найдена.")
        stats = normalize_unfit_houses(subsystem)
        self.stdout.write(
            "NORM merged={merged} rewritten={rewritten} numbers={numbers}".format(**stats)
        )
        self.stdout.flush()
        geocoded = 0
        if not options["no_geocode"]:
            geocoded = geocode_unfit_houses(
                subsystem,
                log=lambda line: (self.stdout.write(line), self.stdout.flush()),
            )
        self.stdout.write(
            self.style.SUCCESS(
                "Непригодные: склеено домов {merged}, адресов приведено {rewritten}, "
                "номеров {numbers}, координат {geocoded}".format(**stats, geocoded=geocoded)
            )
        )

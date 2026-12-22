"""Учётная запись Oracle только на чтение трёх таблиц жилфонда САУМИ."""
from django.core.management.base import BaseCommand

from delayu.services.uzhv_saumi import SaumiError, create_reader


class Command(BaseCommand):
    help = (
        "Завести UZHV_READ: только сеанс и SELECT по SM.OBJECTS, SM.BUILDINGS, SM.PROPERTY. "
        "Пароли читаются из UZHV_SAUMI_ADMIN_PASSWORD и UZHV_SAUMI_PASSWORD и в репозиторий не пишутся."
    )

    def handle(self, *args, **options):
        try:
            self.stdout.write(create_reader())
        except SaumiError as exc:
            self.stderr.write(str(exc))
            return

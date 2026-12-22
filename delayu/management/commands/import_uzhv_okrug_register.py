"""Реестр муниципального жилья по округам (xlsx)."""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services.uzhv_okrug_register import load_okrug_register


class Command(BaseCommand):
    help = "Загружает реестр квартир по четырём округам Краснодара в локальный жилфонд"

    def add_arguments(self, parser):
        parser.add_argument(
            "root",
            nargs="?",
            default=r"C:\laragon\www\uzhv\Архив на 18.12.2026",
            help="Папка с xlsx по округам",
        )

    def handle(self, *args, **options):
        root = Path(options["root"])
        if not root.exists():
            raise CommandError(f"Папка не найдена: {root}")
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if subsystem is None:
            raise CommandError("Подсистема uzhv не найдена")
        stats = load_okrug_register(subsystem, root)
        self.stdout.write(
            "Строк: {rows}. Строк реестра: {register_rows}. Новых домов: {buildings_created}. "
            "Новых помещений: {premises_created}. Обновлено помещений: {premises_updated}. "
            "Лицевых счетов: {accounts_created}. Годов постройки: {years}. "
            "Пропущено: {skipped}.".format(**stats)
        )

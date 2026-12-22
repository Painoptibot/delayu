"""Проверка новых названий документов УЖВ в АИС МПА."""
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services.uzhv_mpa import (
    MpaError,
    backfill_catalog,
    remember_existing_citations,
    sync_mpa_documents,
)


class Command(BaseCommand):
    help = "Проверить новые названия документов контура в АИС МПА и скачать файлы, если акт найден"

    def add_arguments(self, parser):
        parser.add_argument("--subsystem", default="uzhv")
        parser.add_argument(
            "--mark-existing",
            action="store_true",
            help="Запомнить названия, которые уже есть, и не скачивать их",
        )
        parser.add_argument(
            "--backfill",
            action="store_true",
            help="Проверить уже известные названия в АИС МПА и скачать файлы",
        )

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code=options["subsystem"]).first()
        if subsystem is None:
            raise CommandError(f"Контур {options['subsystem']} не найден")
        if options["mark_existing"]:
            created = remember_existing_citations(subsystem)
            self.stdout.write(f"Запомнено существующих названий: {created}.")
            return
        if options["backfill"]:
            try:
                last = None
                for stats, row in backfill_catalog(subsystem):
                    last = stats
                    self.stdout.write(
                        f"{stats['checked']}/{stats['queued']} № {row.act_number} от {row.act_date:%d.%m.%Y}: {row.status}"
                    )
                    self.stdout.flush()
            except MpaError as exc:
                raise CommandError(str(exc)) from exc
            if last is None:
                self.stdout.write("Проверять нечего.")
                return
            self.stdout.write(
                "Проверено: {checked} из {queued}. Найдено: {found}. Файлов: {files}. "
                "Нет в МПА: {missing}. Ошибок: {errors}.".format(**last)
            )
            return
        try:
            stats = sync_mpa_documents(subsystem)
        except MpaError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            "Названий в контуре: {citations}. Новых проверено: {checked}. "
            "Найдено в МПА: {found}. Файлов: {files}. Нет в МПА: {missing}. Ошибок: {errors}.".format(**stats)
        )

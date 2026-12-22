"""Загрузка выгрузки ГАР ФИАС (архив ФНС) по региону; для обновления по расписанию."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from delayu.services import property_gar


class Command(BaseCommand):
    help = "Загружает архив gar_xml (ФНС) по региону: python manage.py property_gar_import архив.zip --region 23"

    def add_arguments(self, parser):
        parser.add_argument("archive", help="ZIP-архив выгрузки ГАР или «demo» для демонстрационной выгрузки")
        parser.add_argument("--region", default="23")
        parser.add_argument("--delta", action="store_true", help="Выгрузка изменений: отсутствующие адреса не гасить")

    def handle(self, *args, **options):
        region = options["region"]
        if options["archive"] == "demo":
            content, name = property_gar.demo_archive(region), "demo"
        else:
            path = Path(options["archive"])
            if not path.is_file():
                raise CommandError(f"Файл не найден: {path}")
            content, name = str(path), path.name
        try:
            log = property_gar.import_archive(content, file_name=name, region=region, full=not options["delta"])
        except property_gar.GarError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"ГАР {region}: добавлено {log.created}, обновлено {log.updated}, "
                          f"стали неактуальными {log.deactivated}. {log.protocol}")

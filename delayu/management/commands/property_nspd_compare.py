"""Пакетная сверка контуров реестра с границами НСПД (по включению PROPERTY_NSPD_ENABLED=1)."""

import time

from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.models_property import PropertyObject, PropertyObjectContour
from delayu.services import property_geo as geo
from delayu.services import property_nspd as nspd


class Command(BaseCommand):
    help = (
        "Сверяет контуры объектов с НСПД: расхождение — задача «Границы расходятся с НСПД» в очереди работ. "
        "Запросы последовательные с паузой, чтобы открытый эндпоинт не блокировал сервер."
    )

    def add_arguments(self, parser):
        parser.add_argument("--subsystem", default="property-krd", help="Код контура")
        parser.add_argument("--limit", type=int, default=50, help="Сколько объектов сверить за запуск")
        parser.add_argument("--delay", type=float, default=2.0, help="Пауза между запросами, секунд")

    def handle(self, *args, **options):
        if not nspd.enabled():
            raise CommandError("Обмен с НСПД не подключён: задайте PROPERTY_NSPD_ENABLED=1")
        subsystem = Subsystem.objects.filter(code=options["subsystem"], industry_template="property").first()
        if subsystem is None:
            raise CommandError(f"Контур {options['subsystem']} не найден")
        contours = (
            PropertyObjectContour.objects.filter(object__subsystem=subsystem, object__status=PropertyObject.Status.ACTIVE)
            .exclude(source=PropertyObjectContour.Source.NSPD).exclude(object__cadastral_number="")
            .select_related("object").order_by("updated_at")
        )
        checked = mismatched = failed = 0
        for contour in contours:
            if checked + failed >= options["limit"]:
                break
            if geo.is_line(contour.geometry):
                continue
            try:
                result = nspd.compare_with_nspd(contour.object)
            except geo.GeoError as exc:
                failed += 1
                self.stdout.write(self.style.WARNING(f"{contour.object.reg_number}: {exc}"))
            else:
                checked += 1
                mismatched += 0 if result["match"] else 1
            time.sleep(max(options["delay"], 0))
        self.stdout.write(f"{subsystem.code}: сверено {checked}, расхождений {mismatched}, ошибок {failed}")

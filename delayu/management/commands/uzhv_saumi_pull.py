"""Пробный забор домов САУМИ в уже существующий жилфонд УЖВ."""
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services.uzhv_saumi import SaumiError, pull_buildings


class Command(BaseCommand):
    help = (
        "Связать дома САУМИ с домами жилфонда УЖВ по адресу и показать сведения САУМИ отдельно. "
        "Поля карточки не перезаписываются, новые дома не создаются, остальные таблицы SM не читаются. "
        "Ноль в --limit и --scan забирает все найденные пары. "
        "Пароль — в UZHV_SAUMI_PASSWORD, не в репозитории. "
        "Боевой контур отличается адресом, службой и паролем."
    )

    def add_arguments(self, parser):
        parser.add_argument("--subsystem", default="uzhv")
        parser.add_argument("--limit", type=int, default=25)
        parser.add_argument("--scan", type=int, default=300)

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code=options["subsystem"]).first()
        if subsystem is None:
            raise CommandError(f"Подсистема {options['subsystem']} не найдена")
        try:
            result = pull_buildings(subsystem, limit=options["limit"], scan=options["scan"])
        except SaumiError as exc:
            raise CommandError(str(exc)) from None
        counts = ", ".join(f"{name} {result['tables'][name]}" for name in result["tables"])
        self.stdout.write(f"Строки в трёх таблицах обмена: {counts}. Источник домов: {result['source']}.")
        self.stdout.write(
            f"В выборке {result['scanned']}: к жилым отнесено {result['residential']}, "
            f"пропущено нежилых {result['skipped']}, без пары в жилфонде {result['unmatched']}, "
            f"повтор ключа {result['already']}, другой дом САУМИ на тот же адрес {result['duplicates']}, "
            f"обновлено сведений {result['refreshed']}, новых связей {result['linked']}, "
            f"карточек со снимком {result['filled']}."
        )
        for item in result["sample"]:
            self.stdout.write(f"{item['saumi_key']}: {item['address']}")
        if not result["linked"]:
            columns = "; ".join(
                f"{name}: {', '.join(result['columns'][name])}" for name in result["columns"]
            )
            self.stdout.write(f"Столбцы: {columns}")

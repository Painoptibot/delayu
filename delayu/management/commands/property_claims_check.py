"""Ежедневная проверка претензионной работы: исполнение претензий и соблюдение графиков реструктуризации."""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.models_property_claims import Restructuring
from delayu.services import property_claims as pc


class Command(BaseCommand):
    help = "Проверяет исполнение претензий и графиков реструктуризации в контурах «АИС Имущество»"

    def add_arguments(self, parser):
        parser.add_argument("--subsystem", help="Код контура; по умолчанию — все контуры «АИС Имущество»")
        parser.add_argument("--date", help="Дата проверки (ГГГГ-ММ-ДД), по умолчанию сегодня")

    def handle(self, *args, **options):
        try:
            today = date.fromisoformat(options["date"]) if options["date"] else None
        except ValueError as exc:
            raise CommandError("Дата в формате ГГГГ-ММ-ДД") from exc
        subsystems = Subsystem.objects.filter(industry_template="property")
        if options["subsystem"]:
            subsystems = subsystems.filter(code=options["subsystem"])
            if not subsystems.exists():
                raise CommandError(f"Контур {options['subsystem']} не найден")
        for subsystem in subsystems:
            stats = pc.check_claims(subsystem, today)
            changed = {"completed": 0, "violated": 0}
            for r in Restructuring.objects.filter(subsystem=subsystem, status=Restructuring.Status.ACTIVE):
                status = pc.check_restructuring(r, today).status
                if status in changed:
                    changed[status] += 1
            self.stdout.write(
                f"{subsystem.code}: претензий проверено {stats['checked']} (исполнено {stats['paid']}, частично "
                f"{stats['partial']}, не исполнено {stats['expired']}); графиков исполнено {changed['completed']}, "
                f"нарушено {changed['violated']}"
            )

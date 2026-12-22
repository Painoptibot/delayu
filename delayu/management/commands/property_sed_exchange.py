"""Регламентный обмен с СЭД по ГОСТ Р 53898-2013 и уведомление о просроченных входящих."""

from django.core.management.base import BaseCommand, CommandError

from delayu.models import Notification, Subsystem
from delayu.services import property_sed as sed


class Command(BaseCommand):
    help = "Отправляет очередь пакетов в СЭД, принимает пакеты из СЭД в контурах «АИС Имущество»"

    def add_arguments(self, parser):
        parser.add_argument("--subsystem", help="Код контура; по умолчанию — все контуры «АИС Имущество»")
        parser.add_argument("--overdue", action="store_true", help="Напомнить исполнителям о просроченных входящих")

    def handle(self, *args, **options):
        subsystems = Subsystem.objects.filter(industry_template="property")
        if options["subsystem"]:
            subsystems = subsystems.filter(code=options["subsystem"])
            if not subsystems.exists():
                raise CommandError(f"Контур {options['subsystem']} не найден")
        for subsystem in subsystems:
            ep = sed.get_endpoint(subsystem)
            if not ep.is_active:
                self.stdout.write(f"{subsystem.code}: обмен отключён")
                continue
            try:
                s = sed.exchange(subsystem)
            except sed.SedError as exc:
                self.stderr.write(f"{subsystem.code}: {exc}")
                continue
            self.stdout.write(
                f"{subsystem.code}: отправлено {s['sent']}, ошибок отправки {s['failed']}; получено {s['received']} "
                f"(входящих {s['incoming']}, регистраций {s['registered']}, отказов {s['refused']}, ошибок {s['errors']})"
            )
            if options["overdue"]:
                n = 0
                for doc in sed.overdue_incoming(subsystem).select_related("assignee", "correspondence"):
                    if doc.assignee_id:
                        Notification.objects.create(
                            user=doc.assignee, subsystem=subsystem, level=Notification.Level.WARNING,
                            title=f"Просрочено исполнение: {doc.title}"[:255], link=f"/property/documents/{doc.pk}/",
                            body=f"Срок {doc.due_date:%d.%m.%Y}, вх. № {doc.reg_number}",
                        )
                        n += 1
                self.stdout.write(f"{subsystem.code}: напоминаний о просрочке {n}")

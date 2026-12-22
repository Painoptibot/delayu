from datetime import date

from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services.property_accrual import accrue_all, month_end
from delayu.services.property_penalty import accrue_penalty_all


class Command(BaseCommand):
    help = "Начисление платы по договорам контура «Имущество» за месяц (и пени на конец месяца)"

    def add_arguments(self, parser):
        parser.add_argument("--period", required=True, help="Месяц в формате YYYY-MM")
        parser.add_argument("--penalty", action="store_true", help="Начислить пени на последний день месяца")

    def handle(self, *args, **opts):
        try:
            year, month = (int(x) for x in opts["period"].split("-"))
            until = month_end(date(year, month, 1))
        except ValueError as exc:
            raise CommandError("Период указывается как YYYY-MM") from exc
        for subsystem in Subsystem.objects.filter(industry_template="property"):
            stats = accrue_all(subsystem, until)
            self.stdout.write(
                f"{subsystem}: обязательств {stats['obligations']}, начислений {stats['accruals']}, сумма {stats['amount']}"
            )
            for err in stats["errors"]:
                self.stderr.write(f"  ошибка: {err}")
            if opts["penalty"]:
                pen = accrue_penalty_all(subsystem, until)
                self.stdout.write(f"  пени на {pen['on_date']:%d.%m.%Y}: начислений {pen['accruals']}, сумма {pen['amount']}")
                for err in pen["errors"]:
                    self.stderr.write(f"  пени, ошибка: {err}")

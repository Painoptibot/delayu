from django.core.management.base import BaseCommand

from delayu.models import Subsystem
from delayu.services import property_deadlines
from delayu.services.property_contracts import check_deadlines


class Command(BaseCommand):
    help = ("Контроль сроков контура «Имущество»: договоры (окончание, просрочка, перевод истёкших) "
            "и единые сроки модулей — уведомления исполнителям и администраторам")

    def handle(self, *args, **opts):
        for subsystem in Subsystem.objects.filter(industry_template="property"):
            stats = check_deadlines(subsystem)
            self.stdout.write(
                f"{subsystem}: истекло {stats['expired']}, событий {stats['messages']}, уведомлений {stats['sent']}"
            )
            sent = property_deadlines.notify(subsystem)
            self.stdout.write(f"{subsystem}: сроков к контролю {sent['items']}, уведомлений {sent['sent']}")

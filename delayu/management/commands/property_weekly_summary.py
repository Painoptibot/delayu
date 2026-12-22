from django.core.cache import cache
from django.core.management.base import BaseCommand

from delayu.models import Subsystem
from delayu.services import property_ai


class Command(BaseCommand):
    help = "Еженедельная сводка руководителю по контуру «Имущество»: факты, текст (модель или без неё), рассылка администраторам"

    def add_arguments(self, parser):
        parser.add_argument("--no-send", action="store_true", help="Только сформировать, без уведомлений")

    def handle(self, *args, **opts):
        for subsystem in Subsystem.objects.filter(industry_template="property"):
            summary = property_ai.weekly_summary(subsystem)
            cache.set(f"property-ai-summary:{subsystem.pk}", summary, 3600 * 24 * 7)
            sent = 0 if opts["no_send"] else property_ai.send_weekly_summary(subsystem, summary)
            mode = summary["model"] or f"без модели ({summary['offline']})"
            self.stdout.write(f"{subsystem}: сводка сформирована, {mode}; уведомлений {sent}")

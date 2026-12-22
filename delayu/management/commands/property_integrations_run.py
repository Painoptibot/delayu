"""Опрос ответов СМЭВ и ежедневный запрос платежей ГИС ГМП (запускать раз в 5 минут)."""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from delayu.models import PropertyExchange, PropertyIntegrationSettings
from delayu.services import property_gisgmp, property_smev


class Command(BaseCommand):
    help = "Забирает ответы СМЭВ по всем подсистемам; раз в сутки запрашивает платежи ГИС ГМП за 3 дня"

    def handle(self, *args, **options):
        today = timezone.localdate()
        for cfg in PropertyIntegrationSettings.objects.select_related("subsystem"):
            subsystem = cfg.subsystem
            stats = property_smev.poll(subsystem)
            line = f"{subsystem.code}: ответов {stats['received']}, сопоставлено {stats['matched']}"
            if stats["errors"]:
                line += f"; ошибки: {'; '.join(stats['errors'][:3])}"
            if cfg.gisgmp_auto_payments and cfg.urn:
                asked_today = PropertyExchange.objects.filter(
                    subsystem=subsystem, service=PropertyExchange.Service.GISGMP_PAYMENTS, author__isnull=True,
                    created_at__date=today,
                ).exists()
                if not asked_today:
                    exchange = property_gisgmp.request_payments(subsystem, today - timedelta(days=3), today)
                    line += f"; запрос платежей ГИС ГМП: {exchange.get_status_display().lower()}"
            self.stdout.write(line)

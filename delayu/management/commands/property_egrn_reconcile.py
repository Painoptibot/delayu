from django.core.management.base import BaseCommand

from delayu.models import PropertyIntegrationSettings
from delayu.services.property_analytics import egrn_state
from delayu.services.property_egrn import request_many


class Command(BaseCommand):
    help = ("Сверка реестра с ЕГРН: запрос выписок по объектам без выписки или с выпиской старше года, "
            "порциями — ответы сопоставляет property_integrations_run")

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100, help="Запросов за запуск на подсистему (квота СМЭВ)")

    def handle(self, *args, **opts):
        for cfg in PropertyIntegrationSettings.objects.select_related("subsystem"):
            rows = [r for r in egrn_state(cfg.subsystem)
                    if r["exchange"] is None or r["state"] == "Выписка старше года"]
            batch = [r["object"] for r in rows[:max(opts["limit"], 0)]]
            result = request_many(batch)
            self.stdout.write(f"{cfg.subsystem.code}: к сверке {len(rows)}, запрошено {len(result['sent'])}, "
                              f"пропущено {len(result['skipped'])}")

from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.models_property_migration import MigrationRun
from delayu.services import property_migration as mig
from delayu.services.property_saumi_source import SourceError


class Command(BaseCommand):
    help = ("Перенос из ПК SAUMI: extract → stage → transform → load → verify. "
            "Источник: csv:<каталог> или oracle:<user>/<password>@<host>:<port>/<service>[#<schema>]")

    def add_arguments(self, parser):
        parser.add_argument("--source", default="")
        parser.add_argument("--abort", type=int, default=None, help="Отметить прогон с этим номером прерванным")
        parser.add_argument("--subsystem", default="property-krd")
        parser.add_argument("--transition-date", type=date.fromisoformat, default=None,
                            help="Дата перехода: сальдо переносится на предыдущий день")
        parser.add_argument("--mapping", default=None, help="Путь к mapping.json (по умолчанию docs/property/migration)")
        parser.add_argument("--stages", default=",".join(mig.STAGES))
        parser.add_argument("--entities", default="", help="Только эти сущности, через запятую")
        parser.add_argument("--run", type=int, default=None, help="Продолжить прогон с этим номером")
        parser.add_argument("--user", default="", help="Пользователь-автор загруженных записей")
        parser.add_argument("--files-root", default="", help="Каталог файлов SAUMI для источника Oracle")

    def handle(self, *args, **o):
        try:
            subsystem = Subsystem.objects.get(code=o["subsystem"])
        except Subsystem.DoesNotExist as exc:
            raise CommandError(f"Нет подсистемы {o['subsystem']}") from exc
        if o["abort"]:
            try:
                run = mig.abort_run(subsystem, o["abort"])
            except mig.MigrationError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(f"{run}: отмечен прерванным")
            return
        if not o["source"]:
            raise CommandError("Укажите --source")
        user_model = get_user_model()
        user = (user_model.objects.filter(username=o["user"]).first() if o["user"]
                else user_model.objects.filter(is_superuser=True, is_active=True).order_by("pk").first())
        stages = [s for s in o["stages"].split(",") if s]
        unknown = set(stages) - set(mig.STAGES)
        if unknown:
            raise CommandError(f"Неизвестные этапы: {', '.join(sorted(unknown))}")
        entities = [e for e in o["entities"].split(",") if e] or None
        run = None
        if o["run"]:
            run = MigrationRun.objects.filter(subsystem=subsystem, number=o["run"]).first()
            if run is None:
                raise CommandError(f"Нет прогона № {o['run']}")
        elif o["transition_date"] is None:
            raise CommandError("Укажите --transition-date")
        transition = o["transition_date"] or run.transition_date
        try:
            run = mig.run_migration(subsystem, source=o["source"], transition_date=transition,
                                    mapping_path=o["mapping"], stages=stages, entities=entities, user=user, run=run,
                                    files_root=o["files_root"])
        except (mig.MigrationError, SourceError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(run.log)
        for entity, stats in run.stats.items():
            self.stdout.write(f"{entity}: {stats}")
        self.stdout.write(f"Длительность этапов, с: {run.timings}")
        if "verify" in stages:
            ok = run.verify.get("ok")
            self.stdout.write(self.style.SUCCESS("Сверка: расхождений нет") if ok else self.style.WARNING("Сверка: есть расхождения"))

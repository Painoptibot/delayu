"""Перенос данных из ПК SAUMI (P11): прогоны, отчёт сверки, протокол замечаний."""

from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import ListView

from delayu.models_property_migration import LegacyIdMap, MigrationIssue, MigrationRun
from delayu.property.registry import PropertyView
from delayu.services import property_migration as mig

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ENTITY_LABELS = {
    "subject": "Субъекты", "object": "Объекты", "version": "История объектов", "right": "Права",
    "value": "Стоимость", "contract": "Договоры", "contract_object": "Объекты договоров",
    "balance": "Сальдо расчётов", "file": "Файлы",
}
STAGE_LABELS = {"extract": "Извлечение", "stage": "Staging", "transform": "Преобразование", "load": "Загрузка",
                "verify": "Сверка"}


class MigrationView(PropertyView):
    module_code = "P11"

    def runs_qs(self):
        return MigrationRun.objects.filter(subsystem=self.get_subsystem())


class MigrationRunListView(MigrationView, ListView):
    template_name = "property/migration_runs.html"
    context_object_name = "runs"
    paginate_by = 30

    def get_queryset(self):
        return (self.runs_qs().select_related("author")
                .annotate(errors=Count("issues", filter=Q(issues__level=MigrationIssue.Level.ERROR)),
                          warnings=Count("issues", filter=Q(issues__level=MigrationIssue.Level.WARNING))))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        mapped = {r["entity"]: r["n"] for r in LegacyIdMap.objects.filter(subsystem=subsystem, entity__in=list(ENTITY_LABELS))
                  .values("entity").annotate(n=Count("pk")).order_by()}
        ctx.update(page_title="Перенос данных из SAUMI", subsystem_code=subsystem.code,
                   mapped=[(ENTITY_LABELS[e], mapped.get(e, 0)) for e in ENTITY_LABELS if e != "version"],
                   mapping_path="docs/property/migration/mapping.json")
        return ctx


class MigrationRunDetailView(MigrationView, ListView):
    template_name = "property/migration_run.html"
    context_object_name = "issues"
    paginate_by = 50

    def get_run(self) -> MigrationRun:
        if not hasattr(self, "run"):
            self.run = get_object_or_404(self.runs_qs().select_related("author"), pk=self.kwargs["pk"])
        return self.run

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            run = self.get_run()
            response = HttpResponse(mig.verify_xlsx(run), content_type=XLSX)
            response["Content-Disposition"] = f'attachment; filename="saumi_run_{run.number}.xlsx"'
            return response
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        run = self.get_run()
        action = request.POST.get("action")
        if action == "resolve":
            if not self.can("change"):
                raise PermissionDenied
            issue = get_object_or_404(MigrationIssue, run=run, pk=request.POST.get("issue"))
            issue.resolution = (request.POST.get("resolution") or "").strip()[:1024]
            issue.resolved = bool(issue.resolution)
            issue.save(update_fields=["resolution", "resolved"])
            if issue.resolved:
                messages.success(request, "Решение по замечанию записано.")
            else:
                messages.warning(request, "Решение не указано — замечание оставлено открытым.")
        elif action == "verify":
            if not self.can("change"):
                raise PermissionDenied
            if run.status == MigrationRun.Status.RUNNING:
                messages.error(request, "Прогон выполняется — сверка будет выполнена в его составе.")
            elif "transform" not in run.stages_done:
                messages.error(request, "Сверка возможна после этапа преобразования.")
            else:
                try:
                    run = mig.run_migration(run.subsystem, source=run.source, transition_date=run.transition_date,
                                            stages=["verify"], user=request.user, run=run)
                except mig.MigrationError as exc:
                    messages.error(request, str(exc))
                else:
                    if run.verify.get("ok"):
                        messages.success(request, "Сверка выполнена: расхождений нет.")
                    else:
                        messages.warning(request, "Сверка выполнена: есть расхождения.")
        elif action == "abort":
            if not self.can("delete"):
                raise PermissionDenied
            try:
                mig.abort_run(run.subsystem, run.number)
                messages.warning(request, "Прогон отмечен прерванным.")
            except mig.MigrationError as exc:
                messages.error(request, str(exc))
        return redirect(request.get_full_path())

    def get_queryset(self):
        qs = self.get_run().issues.all()
        params = self.request.GET
        if params.get("level") in MigrationIssue.Level.values:
            qs = qs.filter(level=params["level"])
        if params.get("entity"):
            qs = qs.filter(entity=params["entity"])
        if params.get("state") == "open":
            qs = qs.filter(resolved=False)
        elif params.get("state") == "resolved":
            qs = qs.filter(resolved=True)
        if params.get("q"):
            qs = qs.filter(Q(legacy_id=params["q"].strip()) | Q(message__icontains=params["q"].strip()))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        run = self.get_run()
        query = self.request.GET.copy()
        query.pop("page", None)
        verify = run.verify or {}
        entities = [{**e, "label": ENTITY_LABELS.get(e["entity"], e["entity"])} for e in verify.get("entities", [])]
        stats = [{"entity": e, "label": ENTITY_LABELS.get(e, e), **s} for e, s in run.stats.items()]
        stats.sort(key=lambda s: mig.ENTITY_ORDER.index(s["entity"]) if s["entity"] in mig.ENTITY_ORDER else 99)
        issue_entities = run.issues.values_list("entity", flat=True).distinct().order_by("entity")
        ctx.update(
            page_title=f"Прогон переноса № {run.number}", run=run, verify=verify,
            balance_day=run.transition_date - timedelta(days=1), entities=entities, stats=stats,
            timings=[(STAGE_LABELS[s], run.timings[s]) for s in mig.STAGES if s in run.timings],
            total_time=round(sum(run.timings.values()), 2) if run.timings else 0,
            stages=[(s, STAGE_LABELS[s], s in run.stages_done) for s in mig.STAGES],
            issue_entities=[(e, ENTITY_LABELS.get(e, e)) for e in issue_entities],
            levels=MigrationIssue.Level.choices, query_string=query.urlencode(), params=self.request.GET,
            open_errors=run.issues.filter(level=MigrationIssue.Level.ERROR, resolved=False).count(),
            can_change=self.can("change"), can_abort=self.can("delete") and run.status == MigrationRun.Status.RUNNING,
        )
        return ctx

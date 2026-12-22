"""P10 «Внешние интеграции»: журнал обмена через СМЭВ, выписки ЕГРН и ЕГРЮЛ, ГИС ГМП, ГАР, почта."""

from __future__ import annotations

from datetime import timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import FormView, ListView, TemplateView

from delayu.models import (
    Claim,
    GarImport,
    GarObject,
    PropertyAccrual,
    PropertyExchange,
    PropertyIntegrationSettings,
    PropertyObject,
    PropertySubject,
)
from delayu.property.forms import style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_egrn as egrn
from delayu.services import property_egrul as egrul
from delayu.services import property_gar as gar
from delayu.services import property_gisgmp as gmp
from delayu.services import property_mail as pmail
from delayu.services import property_persons as persons
from delayu.services import property_smev as smev
from delayu.services.access import user_can

Ex = PropertyExchange
APPLY_MODULE = {Ex.Service.EGRN: "P01", Ex.Service.EGRUL: "P02", Ex.Service.SFR_SNILS: "P02"}


class IntegrationsView(PropertyView):
    module_code = "P10"

    def require(self, action: str, module: str | None = None) -> None:
        if not user_can(self.request.user, module or self.module_code, action):
            raise PermissionDenied

    def exchanges(self):
        return Ex.objects.filter(subsystem=self.get_subsystem())


class HubView(IntegrationsView, ListView):
    template_name = "property/integrations.html"
    context_object_name = "exchanges"
    paginate_by = 50
    page_title = "Внешние интеграции"

    def get_queryset(self):
        qs = self.exchanges().select_related("object", "subject", "author")
        params = self.request.GET
        if params.get("service") in Ex.Service.values:
            qs = qs.filter(service=params["service"])
        if params.get("status") in Ex.Status.values:
            qs = qs.filter(status=params["status"])
        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(key__icontains=q) | Q(object__reg_number__icontains=q) | Q(subject__name__icontains=q))
        return qs

    def post(self, request, *args, **kwargs):
        self.require("create")
        subsystem = self.get_subsystem()
        if request.POST.get("action") == "resend":
            exchange = get_object_or_404(self.exchanges(), pk=request.POST.get("pk"))
            try:
                smev.resend(exchange)
            except smev.SmevError as exc:
                messages.error(request, str(exc))
            else:
                if exchange.status == Ex.Status.SENT:
                    messages.success(request, "Запрос отправлен повторно.")
                else:
                    messages.error(request, f"Отправить не удалось: {exchange.error}")
        stats = smev.poll(subsystem)
        text = f"Получено ответов: {stats['received']}, сопоставлено с запросами: {stats['matched']}."
        if stats["errors"]:
            messages.warning(request, text + " Ошибки: " + "; ".join(stats["errors"][:5]))
        else:
            messages.success(request, text)
        return redirect(request.get_full_path())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        counts = {}
        for service, status, n in self.exchanges().values_list("service", "status").annotate(n=Count("pk")):
            counts.setdefault(service, {})[status] = n
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            cfg=smev.settings_for(self.get_subsystem()),
            services=[{"code": code, "label": label, "counts": counts.get(code, {}),
                       "total": sum(counts.get(code, {}).values()),
                       "problems": counts.get(code, {}).get("error", 0) + counts.get(code, {}).get("rejected", 0)}
                      for code, label in Ex.Service.choices],
            statuses=Ex.Status.choices, service_choices=Ex.Service.choices, filters=self.request.GET,
            query_string=query.urlencode(), waiting=self.exchanges().filter(status=Ex.Status.SENT).count(),
            can_send=self.can("create"), can_settings=self.can("delete"),
        )
        return ctx


class ExchangeDetailView(IntegrationsView, TemplateView):
    template_name = "property/integration_detail.html"

    def get_exchange(self) -> PropertyExchange:
        return get_object_or_404(self.exchanges().select_related("object", "subject", "author", "applied_by", "basis"),
                                 pk=self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        part = request.GET.get("download")
        if part in ("request", "response"):
            exchange = self.get_exchange()
            body = exchange.request_xml if part == "request" else exchange.response_xml
            if not body:
                raise Http404
            response = HttpResponse(body, content_type="application/xml; charset=utf-8")
            response["Content-Disposition"] = f'attachment; filename="{exchange.service}_{exchange.pk}_{part}.xml"'
            return response
        return super().get(request, *args, **kwargs)

    def can_apply(self, exchange) -> bool:
        module = APPLY_MODULE.get(exchange.service)
        return bool(module) and exchange.status == Ex.Status.ANSWERED and user_can(self.request.user, module, "change")

    def post(self, request, *args, **kwargs):
        exchange = self.get_exchange()
        if not self.can_apply(exchange):
            raise PermissionDenied
        action = request.POST.get("action")
        try:
            if action == "close":
                smev.close_reviewed(exchange, user=request.user)
                messages.success(request, "Ответ отмечен как просмотренный, карточка не менялась.")
            elif exchange.service == Ex.Service.EGRN:
                effective = parse_date(request.POST.get("effective") or "") or timezone.localdate()
                applied = egrn.apply_extract(exchange, request.POST.getlist("rows"), user=request.user, effective=effective)
                messages.success(request, f"Внесено в карточку с {effective:%d.%m.%Y}: {', '.join(applied)}. "
                                          "Выписка сохранена документом-основанием.")
            elif exchange.service == Ex.Service.SFR_SNILS:
                persons.apply_snils(exchange, user=request.user)
                messages.success(request, "СНИЛС внесён в карточку субъекта, прежнее значение — в истории.")
            else:
                applied = egrul.apply(exchange, request.POST.getlist("rows"), user=request.user)
                messages.success(request, f"Реквизиты обновлены: {', '.join(applied)}. Прежние значения — в истории субъекта.")
        except (egrn.EgrnError, egrul.EgrulError, persons.PersonsError, smev.SmevError) as exc:
            messages.error(request, str(exc))
        return redirect("property-integration", pk=exchange.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        exchange = self.get_exchange()
        ctx.update(
            exchange=exchange, page_title=str(exchange), dates=_dates(exchange.result),
            request_pretty=smev.pretty(exchange.request_xml), response_pretty=smev.pretty(exchange.response_xml),
            diff=list(enumerate(exchange.diff)), can_apply=self.can_apply(exchange),
            accruals=exchange.accruals.select_related("contract")[:200]
            if exchange.service == Ex.Service.GISGMP_CHARGES else [],
            today=timezone.localdate(), gmp_status=gmp.STATUS,
        )
        return ctx


def _dates(result: dict) -> dict:
    """Даты из ответа ведомства (ISO-строки) — объектами date для вывода в шаблоне."""
    rows = {key: smev.parse_date(result.get(key)) for key in ("date", "cadastral_value_date", "terminated")}
    rows["rights"] = [{**r, "date": smev.parse_date(r.get("date"))} for r in result.get("rights", [])]
    rows["encumbrances"] = [{**r, "start": smev.parse_date(r.get("start")), "end": smev.parse_date(r.get("end"))}
                            for r in result.get("encumbrances", [])]
    return rows


class EgrnRequestView(IntegrationsView, TemplateView):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.require("create")
        self.require("view", "P01")
        ids = [i for i in request.POST.getlist("ids") if i.isdigit()]
        if not ids:
            messages.error(request, "Отметьте объекты для запроса выписки ЕГРН.")
            return redirect(request.META.get("HTTP_REFERER") or reverse("property-registry"))
        objects = PropertyObject.objects.filter(subsystem=self.get_subsystem(), pk__in=ids[:500]).order_by("reg_number")
        result = egrn.request_many(objects, author=request.user)
        for reason in result["skipped"][:10]:
            messages.warning(request, reason)
        sent = result["sent"]
        if len(sent) == 1 and not result["skipped"]:
            return redirect("property-integration", pk=sent[0].pk)
        messages.success(request, f"Запросов выписки ЕГРН отправлено: {len(sent)}.")
        return redirect(f"{reverse('property-integrations')}?service=egrn")


class EgrulRequestView(IntegrationsView, TemplateView):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.require("create")
        self.require("view", "P02")
        subject = get_object_or_404(PropertySubject, subsystem=self.get_subsystem(), pk=kwargs["pk"])
        try:
            exchange = egrul.request(subject, author=request.user)
        except egrul.EgrulError as exc:
            messages.error(request, str(exc))
            return redirect("property-subject-detail", pk=subject.pk)
        return redirect("property-integration", pk=exchange.pk)


class PersonRequestView(IntegrationsView, TemplateView):
    """Запросы о лице: МВД, ЗАГС, СФР, витрина ЕГРН, отправка через Госпочту."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.require("create")
        self.require("view", "P02")
        subject = get_object_or_404(PropertySubject, subsystem=self.get_subsystem(), pk=kwargs["pk"])
        try:
            exchange = persons.request(subject, request.POST.get("service", ""), author=request.user,
                                       passport=request.POST.get("passport", ""),
                                       document_title=request.POST.get("document_title", "").strip())
        except persons.PersonsError as exc:
            messages.error(request, str(exc))
            return redirect("property-subject-detail", pk=subject.pk)
        return redirect("property-integration", pk=exchange.pk)


class SettingsForm(forms.ModelForm):
    class Meta:
        model = PropertyIntegrationSettings
        fields = ["transport", "mnemonic", "test_mode", "adapter_url", "adapter_dir", "urn", "gisgmp_kbk",
                  "gisgmp_auto_payments", "gar_region"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_urn(self):
        urn = self.cleaned_data["urn"].strip().upper()
        if urn:
            try:
                gmp.urn_digits(urn)
            except gmp.GisGmpError as exc:
                raise forms.ValidationError("УРН — 6 знаков: цифры 0–9 и буквы A–F") from exc
        return urn

    def clean_gisgmp_kbk(self):
        kbk = self.cleaned_data["gisgmp_kbk"].strip()
        if kbk and len(kbk) != 20:
            raise forms.ValidationError("КБК — 20 знаков")
        return kbk

    def clean(self):
        data = super().clean()
        transport = data.get("transport")
        if transport == PropertyIntegrationSettings.Transport.HTTP and not data.get("adapter_url"):
            self.add_error("adapter_url", "Для HTTP-интерфейса укажите адрес адаптера")
        if transport == PropertyIntegrationSettings.Transport.FILES and not data.get("adapter_dir"):
            self.add_error("adapter_dir", "Для обмена через каталоги укажите каталог")
        if transport != PropertyIntegrationSettings.Transport.EMULATOR and not data.get("mnemonic"):
            self.add_error("mnemonic", "Для работы через адаптер укажите мнемонику ИС")
        return data


class SettingsView(IntegrationsView, FormView):
    template_name = "property/integration_settings.html"
    form_class = SettingsForm
    required_action = "delete"
    page_title = "Настройки интеграций"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = smev.settings_for(self.get_subsystem())
        return kwargs

    def form_valid(self, form):
        form.save()
        messages.success(self.request, "Настройки интеграций сохранены.")
        return redirect("property-integrations")


class GisGmpView(IntegrationsView, TemplateView):
    template_name = "property/integration_gisgmp.html"
    page_title = "ГИС ГМП"

    def period(self):
        today = timezone.localdate()
        params = self.request.POST if self.request.method == "POST" else self.request.GET
        due_from = parse_date(params.get("due_from") or "") or today.replace(day=1) - timedelta(days=365)
        due_to = parse_date(params.get("due_to") or "") or today + timedelta(days=31)
        return due_from, due_to

    def post(self, request, *args, **kwargs):
        self.require("create")
        subsystem = self.get_subsystem()
        action = request.POST.get("action")
        try:
            if action == "send":
                self.require("view", "P04")
                due_from, due_to = self.period()
                self._report(gmp.send_charges(subsystem, list(gmp.candidates(subsystem, due_from=due_from, due_to=due_to)),
                                              user=request.user), "Передано начислений")
            elif action == "clarify":
                self.require("change", "P04")
                self._report(gmp.send_charges(subsystem, gmp.needs_clarify(subsystem), user=request.user,
                                              change="clarify"), "Направлено уточнений")
            elif action == "cancel":
                self.require("change", "P04")
                accrual = get_object_or_404(PropertyAccrual, contract__subsystem=subsystem, pk=request.POST.get("pk"))
                reason = (request.POST.get("reason") or "").strip()
                if not reason:
                    messages.error(request, "Укажите причину аннулирования.")
                else:
                    self._report(gmp.send_charges(subsystem, [accrual], user=request.user, change="cancel", reason=reason),
                                 "Направлено аннулирований")
            elif action == "payments":
                self.require("change", "P05")
                start = parse_date(request.POST.get("start") or "")
                end = parse_date(request.POST.get("end") or "")
                if not start or not end:
                    messages.error(request, "Укажите период поступления платежей.")
                else:
                    exchange = gmp.request_payments(subsystem, start, end, user=request.user)
                    if exchange.status == Ex.Status.APPLIED:
                        r = exchange.result
                        messages.success(request, f"Платежей получено: {r['received']}, новых: {r['created']}, "
                                                  f"разнесено: {r['allocated']}, сквитировано начислений: {r['settled']}.")
                    elif exchange.status == Ex.Status.SENT:
                        messages.success(request, "Запрос платежей отправлен, ответ придёт при следующем опросе.")
                    else:
                        messages.error(request, f"Запрос не выполнен: {exchange.error}")
        except gmp.GisGmpError as exc:
            messages.error(request, str(exc))
        return redirect(request.get_full_path())

    def _report(self, result: dict, label: str) -> None:
        for reason in result["skipped"][:10]:
            messages.warning(self.request, reason)
        failed = [e for e in result["exchanges"] if e.status in (Ex.Status.ERROR, Ex.Status.REJECTED)]
        for e in failed:
            messages.error(self.request, f"Пакет не принят: {e.error}")
        rejected = sum(len(e.result.get("rejected", [])) for e in result["exchanges"])
        accepted = sum(e.result.get("accepted", 0) for e in result["exchanges"])
        waiting = sum(1 for e in result["exchanges"] if e.status == Ex.Status.SENT)
        text = f"{label}: {result['sent']}"
        if accepted or rejected:
            text += f"; принято: {accepted}, отклонено: {rejected}"
        if waiting:
            text += f"; пакетов ждут ответа: {waiting}"
        if result["sent"] or not result["skipped"]:
            messages.success(self.request, text + ".")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        due_from, due_to = self.period()
        today = timezone.localdate()
        counts = gmp.status_counts(subsystem)
        q = (self.request.GET.get("q") or "").strip()
        accruals = (PropertyAccrual.objects.filter(contract__subsystem=subsystem, kind__in=gmp.CHARGE_KINDS)
                    .exclude(gis_gmp_status="").select_related("contract__tenant").order_by("-due_date", "-pk"))
        if q:
            accruals = accruals.filter(Q(uin__icontains=q) | Q(contract__number__icontains=q))
        ctx.update(
            cfg=smev.settings_for(subsystem), due_from=due_from, due_to=due_to,
            candidates=gmp.candidates(subsystem, due_from=due_from, due_to=due_to).count(),
            clarify=gmp.needs_clarify(subsystem),
            counts=[(code, label, counts.get(code, 0)) for code, label in gmp.STATUS.items()],
            not_sent=counts.get("", 0), accruals=accruals[:100], q=q, status_labels=gmp.STATUS,
            start=today - timedelta(days=30), end=today,
            exchanges=self.exchanges().filter(service__in=(Ex.Service.GISGMP_CHARGES, Ex.Service.GISGMP_PAYMENTS))[:15],
            can_send=self.can("create") and user_can(self.request.user, "P04", "view"),
            can_change=self.can("create") and user_can(self.request.user, "P04", "change"),
            can_payments=self.can("create") and user_can(self.request.user, "P05", "change"),
        )
        return ctx


class GarUploadForm(forms.Form):
    file = forms.FileField(label="Архив выгрузки ГАР (ZIP)")
    full = forms.BooleanField(label="Полная выгрузка: отсутствующие в ней адреса станут неактуальными", required=False,
                              initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class GarView(IntegrationsView, TemplateView):
    template_name = "property/integration_gar.html"
    page_title = "Адреса ГАР"

    def post(self, request, *args, **kwargs):
        subsystem = self.get_subsystem()
        cfg = smev.settings_for(subsystem)
        action = request.POST.get("action")
        try:
            if action in ("upload", "demo"):
                self.require("delete")
                if action == "demo":
                    log = gar.import_archive(gar.demo_archive(cfg.gar_region), file_name="Демонстрационная выгрузка ГАР",
                                             region=cfg.gar_region, user=request.user)
                else:
                    form = GarUploadForm(request.POST, request.FILES)
                    if not form.is_valid():
                        messages.error(request, "Выберите ZIP-архив выгрузки ГАР.")
                        return redirect("property-gar")
                    upload = form.cleaned_data["file"]
                    log = gar.import_archive(upload, file_name=upload.name, region=cfg.gar_region,
                                             full=form.cleaned_data["full"], user=request.user)
                messages.success(request, f"ГАР загружен: добавлено {log.created}, обновлено {log.updated}, "
                                          f"стали неактуальными {log.deactivated}.")
            elif action == "bind":
                self.require("change", "P01")
                obj = get_object_or_404(PropertyObject, subsystem=subsystem, pk=request.POST.get("pk"))
                target = get_object_or_404(GarObject, guid=request.POST.get("guid"), is_active=True)
                gar.bind(obj, target, user=request.user, replace_address=request.POST.get("replace") == "1")
                messages.success(request, f"{obj.reg_number}: адрес привязан к ГАР — {target.full_address}.")
            elif action == "auto":
                self.require("change", "P01")
                r = gar.auto_bind(subsystem, region=cfg.gar_region, user=request.user)
                messages.success(request, f"Привязано однозначно: {r['bound']}; требуют выбора вручную: {r['skipped']}.")
        except gar.GarError as exc:
            messages.error(request, str(exc))
        return redirect(request.get_full_path())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        cfg = smev.settings_for(subsystem)
        q = (self.request.GET.get("q") or "").strip()
        objects = PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
                                                kind__in=gar.ADDRESSED_KINDS)
        ctx.update(
            cfg=cfg, q=q, results=list(gar.search(q, region=cfg.gar_region)) if q else [],
            suggestions=gar.suggestions(subsystem, region=cfg.gar_region, limit=50),
            imports=GarImport.objects.filter(region=cfg.gar_region)[:10],
            gar_total=GarObject.objects.filter(region=cfg.gar_region, is_active=True).count(),
            bound=objects.exclude(gar_guid="").count(), total=objects.exclude(address="").count(),
            upload_form=GarUploadForm(), can_load=self.can("delete"),
            can_bind=user_can(self.request.user, "P01", "change"),
        )
        return ctx


class ClaimEmailView(PropertyView, TemplateView):
    module_code = "P06"
    required_action = "change"
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        claim = get_object_or_404(Claim, subsystem=self.get_subsystem(), pk=kwargs["pk"])
        try:
            to = pmail.send_claim(claim, user=request.user)
        except (pmail.MailError, ValueError) as exc:
            messages.error(request, f"Письмо не отправлено: {exc}")
        else:
            messages.success(request, f"Претензия направлена на {to} и отмечена отправленной.")
        return redirect("property-claim-detail", pk=claim.pk)


class RentNoticeMailView(PropertyView, TemplateView):
    module_code = "P04"
    required_action = "change"
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        start = parse_date(request.POST.get("start") or "")
        end = parse_date(request.POST.get("end") or "") or start
        if not start:
            messages.error(request, "Не указана дата изменения платы.")
            return redirect("property-indexation")
        result = pmail.send_rent_notices(self.get_subsystem(), start, end)
        if result["sent"]:
            messages.success(request, f"Уведомлений отправлено: {len(result['sent'])}.")
        for line in result["failed"][:10]:
            messages.warning(request, f"Не отправлено — {line}")
        if not result["sent"] and not result["failed"]:
            messages.info(request, "Изменений платы в этом периоде нет.")
        return redirect("property-indexation")

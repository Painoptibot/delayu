"""Документы и СЭД (P07): реестр, карточка, согласование, подписи, обмен с СЭД, маршруты."""

from __future__ import annotations

import base64
import binascii
import io
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlencode

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import FormView, ListView, TemplateView

from delayu.models import (
    BPMTemplate,
    DocumentApprovalStep,
    DocumentSignature,
    IntegrationMessage,
    LeaseContract,
    PropertyDocument,
    PropertyObject,
    PropertySubject,
)
from delayu.property.forms import DATE_WIDGET, style_fields
from delayu.property.registry import PropertyView
from delayu.services import property_docs as pd
from delayu.services import property_sed as sed
from delayu.services import property_signatures as ps

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ERRORS = (pd.DocError, sed.SedError, ps.SignatureError)
MAX_SIG = 2 * 1024 * 1024


def _users():
    return get_user_model().objects.filter(is_active=True).order_by("last_name", "first_name", "username")


def _user_label(u) -> str:
    return u.get_full_name() or u.get_username()


class DocsView(PropertyView):
    module_code = "P07"

    def docs_qs(self):
        return PropertyDocument.objects.filter(subsystem=self.get_subsystem())

    def require(self, action: str) -> None:
        if not self.can(action):
            raise PermissionDenied


# --- реестр ---------------------------------------------------------------------------------

class DocumentListView(DocsView, ListView):
    template_name = "property/documents_list.html"
    context_object_name = "documents"
    paginate_by = 50

    def get_queryset(self):
        g = self.request.GET
        qs = pd.documents_qs(self.get_subsystem(), {k: g.get(k, "") for k in ("direction", "category", "status", "sed_status", "q")})
        mine = g.get("mine")
        user = self.request.user
        if mine == "approval":
            qs = qs.filter(approval_steps__approver=user, approval_steps__status=DocumentApprovalStep.Status.PENDING)
        elif mine == "tasks":
            qs = qs.filter(assignee=user, status__in=PropertyDocument.OPEN_IN)
        elif mine == "overdue":
            qs = qs.filter(direction=PropertyDocument.Direction.IN, status__in=PropertyDocument.OPEN_IN,
                           due_date__lt=timezone.localdate())
        return qs.distinct()

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "xlsx":
            return self.export_xlsx()
        return super().get(request, *args, **kwargs)

    def export_xlsx(self):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Документы"
        ws.append(["Рег. номер", "Дата", "Направление", "Вид", "Заголовок", "Корреспондент", "Номер отправителя",
                   "Договор", "Объект", "Исполнитель", "Срок", "Статус", "Статус в СЭД", "Номер в СЭД"])
        for d in self.get_queryset().select_related("correspondence", "contract", "property_object", "assignee").iterator(chunk_size=1000):
            ws.append([d.reg_number, d.reg_date, d.get_direction_display(), d.get_category_display(), d.title, d.counterparty,
                       d.ext_number, d.contract.number if d.contract_id else "", d.property_object.reg_number if d.property_object_id else "",
                       _user_label(d.assignee) if d.assignee_id else "", d.due_date, d.get_status_display(),
                       d.get_sed_status_display() if d.sed_status else "", d.sed_number])
        for col, width in zip("ABCDEFGHIJKLMN", (14, 11, 12, 18, 60, 40, 16, 16, 16, 24, 11, 18, 22, 16), strict=True):
            ws.column_dimensions[col].width = width
        buf = io.BytesIO()
        wb.save(buf)
        response = HttpResponse(buf.getvalue(), content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="documents_{timezone.localdate():%Y%m%d}.xlsx"'
        return response

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        base = self.docs_qs()
        user = self.request.user
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            page_title="Документы",
            counters={
                "in_work": base.filter(direction=PropertyDocument.Direction.IN, status__in=PropertyDocument.OPEN_IN).count(),
                "overdue": base.filter(direction=PropertyDocument.Direction.IN, status__in=PropertyDocument.OPEN_IN,
                                       due_date__lt=timezone.localdate()).count(),
                "approval": base.filter(approval_steps__approver=user, approval_steps__status=DocumentApprovalStep.Status.PENDING).count(),
                "tasks": base.filter(assignee=user, status__in=PropertyDocument.OPEN_IN).count(),
                "sed_errors": base.filter(sed_status__in=(PropertyDocument.SedStatus.ERROR, PropertyDocument.SedStatus.REFUSED)).count(),
            },
            directions=PropertyDocument.Direction.choices, categories=PropertyDocument.Category.choices,
            statuses=PropertyDocument.Status.choices, sed_statuses=[c for c in PropertyDocument.SedStatus.choices if c[0]],
            filters=self.request.GET, query_string=query.urlencode(), today=timezone.localdate(),
            can_create=self.can("create"), can_admin=self.can("delete"),
        )
        return ctx


# --- создание -------------------------------------------------------------------------------

class DocumentForm(forms.Form):
    direction = forms.ChoiceField(label="Направление", choices=PropertyDocument.Direction.choices)
    category = forms.ChoiceField(label="Вид документа", choices=PropertyDocument.Category.choices)
    title = forms.CharField(label="Заголовок", max_length=500)
    summary = forms.CharField(label="Краткое содержание", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    counterparty = forms.CharField(label="Корреспондент", max_length=500, required=False,
                                   help_text="Если пусто — наименование правообладателя по договору.")
    contract_number = forms.CharField(label="Договор (номер)", max_length=64, required=False)
    object_number = forms.CharField(label="Объект (реестровый номер)", max_length=64, required=False)
    subject_inn = forms.CharField(label="Контрагент (ИНН)", max_length=12, required=False)
    file = forms.FileField(label="Файл документа", required=False)
    ext_number = forms.CharField(label="Номер у отправителя", max_length=64, required=False)
    ext_date = forms.DateField(label="Дата у отправителя", required=False, widget=DATE_WIDGET)
    assignee = forms.ModelChoiceField(label="Исполнитель", queryset=get_user_model().objects.none(), required=False)
    due_date = forms.DateField(label="Срок исполнения", required=False, widget=DATE_WIDGET)
    route = forms.ModelChoiceField(label="Маршрут согласования", queryset=BPMTemplate.objects.none(), required=False)

    def __init__(self, *args, subsystem=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.subsystem = subsystem
        self.fields["assignee"].queryset = _users()
        self.fields["assignee"].label_from_instance = _user_label
        self.fields["route"].queryset = pd.routes(subsystem)
        style_fields(self)

    def clean_file(self):
        f = self.cleaned_data.get("file")
        if f and f.size > pd.MAX_FILE_SIZE:
            raise forms.ValidationError("Файл больше 50 МБ")
        return f

    def clean(self):
        data = super().clean()
        sub = self.subsystem
        num = (data.get("contract_number") or "").strip()
        data["contract"] = None
        if num:
            data["contract"] = LeaseContract.objects.filter(subsystem=sub, number=num).first()
            if data["contract"] is None:
                self.add_error("contract_number", "Договор с таким номером не найден")
        reg = (data.get("object_number") or "").strip()
        data["property_object"] = None
        if reg:
            data["property_object"] = PropertyObject.objects.filter(subsystem=sub, reg_number=reg).first()
            if data["property_object"] is None:
                self.add_error("object_number", "Объект с таким реестровым номером не найден")
        inn = (data.get("subject_inn") or "").strip()
        data["subject"] = None
        if inn:
            data["subject"] = PropertySubject.objects.filter(subsystem=sub, inn=inn).first()
            if data["subject"] is None:
                self.add_error("subject_inn", "Контрагент с таким ИНН не найден")
        if data.get("direction") == PropertyDocument.Direction.IN and not data.get("file"):
            self.add_error("file", "Приложите скан или файл входящего документа")
        return data


class DocumentCreateView(DocsView, FormView):
    template_name = "property/document_form.html"
    form_class = DocumentForm
    required_action = "create"

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        kw["subsystem"] = self.get_subsystem()
        return kw

    def get_initial(self):
        g = self.request.GET
        initial = {"direction": g.get("direction") if g.get("direction") in PropertyDocument.Direction.values else "out",
                   "category": g.get("category") if g.get("category") in PropertyDocument.Category.values else "letter"}
        sub = self.get_subsystem()
        if g.get("contract", "").isdigit():
            c = LeaseContract.objects.filter(subsystem=sub, pk=int(g["contract"])).first()
            if c:
                initial["contract_number"] = c.number
        if g.get("object", "").isdigit():
            o = PropertyObject.objects.filter(subsystem=sub, pk=int(g["object"])).first()
            if o:
                initial["object_number"] = o.reg_number
        return initial

    def form_valid(self, form):
        d = form.cleaned_data
        f = d.get("file")
        try:
            doc = pd.create_document(
                self.get_subsystem(), self.request.user, direction=d["direction"], category=d["category"], title=d["title"],
                summary=d["summary"], counterparty=d["counterparty"], subject=d["subject"], property_object=d["property_object"],
                contract=d["contract"], file_name=f.name if f else "", content=f.read() if f else None,
                ext_number=d["ext_number"], ext_date=d["ext_date"], assignee=d["assignee"], due_date=d["due_date"],
                route=d["route"],
            )
        except pd.DocError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, "Документ создан.")
        return redirect("property-document-detail", pk=doc.pk)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["page_title"] = "Новый документ"
        return ctx


# --- карточка -------------------------------------------------------------------------------

def _download(f, name: str | None = None):
    if f is None:
        raise Http404
    return FileResponse(f.open("rb"), as_attachment=True, filename=name or Path(f.name).name)


class DocumentDetailView(DocsView, TemplateView):
    template_name = "property/document_detail.html"

    def get_doc(self) -> PropertyDocument:
        return get_object_or_404(self.docs_qs().select_related(
            "correspondence", "contract", "property_object", "subject", "file", "assignee", "author", "route", "task", "claim",
            "lawsuit"), pk=self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        self.doc = self.get_doc()
        dl = request.GET.get("download", "")
        if dl == "file" and self.doc.file_id:
            return _download(self.doc.file.file)
        if dl.startswith("version:"):
            versions = self.doc.file.version_siblings() if self.doc.file_id else []
            f = next((v for v in versions if str(v.pk) == dl[8:]), None)
            return _download(f.file if f else None)
        if dl.startswith("att:"):
            f = self.doc.attachments.filter(pk=dl[4:] if dl[4:].isdigit() else 0).first()
            return _download(f.file if f else None)
        if dl.startswith("sig:"):
            s = self.doc.signatures.filter(pk=dl[4:] if dl[4:].isdigit() else 0).first()
            return _download(s.signature if s else None)
        if dl == "stamp":
            try:
                content, name = ps.stamped_copy(self.doc)
            except ps.SignatureError as exc:
                messages.error(request, str(exc))
                return redirect(request.path)
            response = HttpResponse(content, content_type=DOCX)
            response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name)}"
            return response
        if request.GET.get("xml", "").isdigit():
            msg = get_object_or_404(sed.journal(self.get_subsystem()), pk=int(request.GET["xml"]), payload__document=self.doc.pk)
            return HttpResponse(msg.payload.get("xml", ""), content_type="application/xml; charset=utf-8")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.doc = doc = self.get_doc()
        action = request.POST.get("action", "")
        user = request.user
        p = request.POST
        try:
            if action == "decide":
                pd.decide(doc, user, approved=p.get("decision") == "approve", comment=p.get("comment", ""))
                messages.success(request, "Решение по согласованию записано.")
            elif action == "approval":
                self.require("create")
                route = pd.routes(doc.subsystem).filter(pk=p.get("route") or 0).first()
                approvers = list(_users().filter(pk__in=p.getlist("approvers"))) if p.getlist("approvers") else None
                if approvers:
                    order = {int(x): i for i, x in enumerate(p.getlist("approvers")) if x.isdigit()}
                    approvers.sort(key=lambda u: order.get(u.pk, 0))
                pd.start_approval(doc, user, route=route, approvers=approvers)
                messages.success(request, "Документ направлен на согласование.")
            elif action == "register":
                self.require("create")
                pd.register(doc, user)
                messages.success(request, f"Документ зарегистрирован: № {doc.reg_number}.")
            elif action == "sed":
                self.require("change")
                sed.queue_document(doc, user)
                stats = sed.exchange(doc.subsystem, user)
                doc.refresh_from_db()
                messages.success(request, f"Документ передан в СЭД. {doc.get_sed_status_display()}"
                                          + (f": № {doc.sed_number} от {doc.sed_date:%d.%m.%Y}" if doc.sed_number else "")
                                          + (f". Ошибок обмена: {stats['errors'] + stats['failed']}" if stats["errors"] + stats["failed"] else "."))
            elif action == "file":
                self.require("change")
                f = request.FILES.get("file")
                if not f:
                    raise pd.DocError("Выберите файл")
                pd.replace_file(doc, user, f.name, f.read())
                messages.success(request, "Загружена новая версия файла.")
            elif action == "attach":
                self.require("change")
                f = request.FILES.get("file")
                if not f:
                    raise pd.DocError("Выберите файл")
                doc.attachments.add(pd.store_file(doc.subsystem, user, title=f"Приложение: {f.name}", name=f.name, content=f.read(),
                                                  doc_type="attachment"))
                messages.success(request, "Приложение добавлено.")
            elif action in ("sign", "sign_browser"):
                self.require("change")
                raw, name = self._signature_input(action)
                sig = ps.attach_signature(doc, raw, user, filename=name)
                (messages.success if sig.status == DocumentSignature.Status.VALID else messages.warning)(
                    request, f"Подпись {sig.signer_name or ''}: {sig.get_status_display().lower()}.")
            elif action == "recheck":
                self.require("change")
                sig = get_object_or_404(doc.signatures, pk=p.get("signature") or 0)
                ps.recheck(sig)
                messages.info(request, f"Повторная проверка: {sig.get_status_display().lower()}.")
            elif action == "assign":
                self.require("change")
                assignee = _users().filter(pk=p.get("assignee") or 0).first()
                due = p.get("due_date") or None
                pd.assign(doc, user, assignee=assignee, due_date=_date(due), comment=p.get("comment", ""))
                messages.success(request, f"Поручено: {_user_label(assignee)}.")
            elif action == "execute":
                if not (self.can("change") or doc.assignee_id == user.pk):
                    raise PermissionDenied
                pd.execute(doc, user, note=p.get("note", ""))
                if doc.sed_status:
                    sed.exchange(doc.subsystem, user)
                messages.success(request, "Документ исполнен." + (" Отчёт направлен в СЭД." if doc.sed_status else ""))
            elif action == "cancel":
                self.require("change")
                pd.cancel(doc, user, reason=p.get("reason", ""))
                messages.info(request, "Документ аннулирован.")
            else:
                messages.error(request, "Неизвестное действие")
        except ERRORS as exc:
            messages.error(request, str(exc))
        return redirect(request.path)

    def _signature_input(self, action: str) -> tuple[bytes, str]:
        if action == "sign_browser":
            text = (self.request.POST.get("signature") or "").strip()
            if not text:
                raise ps.SignatureError("Подпись не получена от плагина")
            try:
                raw = base64.b64decode(text, validate=False)
            except (binascii.Error, ValueError) as exc:
                raise ps.SignatureError("Подпись от плагина повреждена") from exc
            return raw, ""
        f = self.request.FILES.get("signature")
        if not f:
            raise ps.SignatureError("Выберите файл подписи (.sig, .sgn, .p7s)")
        if f.size > MAX_SIG:
            raise ps.SignatureError("Файл подписи больше 2 МБ")
        return f.read(), f.name

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        doc = self.doc
        user = self.request.user
        step = pd.current_step(doc)
        can_change = self.can("change")
        ctx.update(
            page_title=str(doc), doc=doc, file_name=Path(doc.file.file.name).name if doc.file_id else "", steps=doc.approval_steps.select_related("approver"), current=step,
            my_step=step is not None and step.approver_id == user.pk,
            versions=doc.file.version_siblings() if doc.file_id else [],
            attachments=doc.attachments.all(), signatures=doc.signatures.all(),
            valid_signatures=doc.signatures.filter(status=DocumentSignature.Status.VALID, file_id=doc.file_id).exists(),
            sed_messages=sed.journal(doc.subsystem).filter(payload__document=doc.pk)[:30],
            routes=pd.routes(doc.subsystem), users=_users(), today=timezone.localdate(),
            can_create=self.can("create"), can_change=can_change,
            can_edit=can_change and doc.status in pd.EDITABLE,
            can_execute=doc.direction == PropertyDocument.Direction.IN and doc.status in PropertyDocument.OPEN_IN
            and (can_change or doc.assignee_id == user.pk),
            can_sed=can_change and doc.direction != PropertyDocument.Direction.IN and doc.correspondence_id
            and doc.sed_status in ("", PropertyDocument.SedStatus.ERROR, PropertyDocument.SedStatus.REFUSED)
            and doc.status not in (PropertyDocument.Status.CANCELLED,),
            sed_endpoint=sed.get_endpoint(doc.subsystem),
            cades_api_url=getattr(settings, "DELAYU_CADESPLUGIN_URL", "/static/vendor/cryptopro/cadesplugin_api.js"),
            tsa_url=getattr(settings, "DELAYU_KEP_TSA_URL", ""), policy_note=ps.signature_policy_note(),
            overdue=doc.direction == PropertyDocument.Direction.IN and doc.status in PropertyDocument.OPEN_IN
            and doc.due_date is not None and doc.due_date < timezone.localdate(),
        )
        return ctx


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


# --- обмен с СЭД ----------------------------------------------------------------------------

class SedSettingsForm(forms.Form):
    is_active = forms.BooleanField(label="Обмен включён", required=False)
    transport = forms.ChoiceField(label="Режим", choices=(("emulator", "Встроенный эмулятор СЭД"),
                                                          ("folder", "Каталоги обмена (шлюз СЭД)")))
    folder = forms.CharField(label="Каталог обмена", max_length=500,
                             help_text="Внутри создаются to_sed (исходящие пакеты) и from_sed (пакеты от СЭД).")
    org_name = forms.CharField(label="Наименование отправителя", max_length=255)
    org_uid = forms.CharField(label="Идентификатор участника обмена", max_length=64)
    peer_name = forms.CharField(label="Наименование СЭД-получателя", max_length=255)
    default_assignee = forms.ModelChoiceField(label="Исполнитель входящих по умолчанию", queryset=get_user_model().objects.none(),
                                              required=False)
    service_user = forms.ModelChoiceField(label="Служебный пользователь обмена", queryset=get_user_model().objects.none(),
                                          required=False, help_text="От его имени регистрируются входящие из СЭД.")
    max_retries = forms.IntegerField(label="Повторов при ошибке", min_value=1, max_value=20)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("default_assignee", "service_user"):
            self.fields[name].queryset = _users()
            self.fields[name].label_from_instance = _user_label
        style_fields(self)


class SedView(DocsView, TemplateView):
    template_name = "property/sed.html"

    def get_ep(self):
        return sed.get_endpoint(self.get_subsystem())

    def get_form(self, data=None):
        ep = self.get_ep()
        cfg = ep.config
        User = get_user_model()
        initial = {**cfg, "is_active": ep.is_active, "max_retries": ep.max_retries,
                   "default_assignee": User.objects.filter(pk=cfg.get("default_assignee")).first(),
                   "service_user": User.objects.filter(pk=cfg.get("service_user")).first()}
        return SedSettingsForm(data, initial=initial)

    def get(self, request, *args, **kwargs):
        if request.GET.get("xml", "").isdigit():
            msg = get_object_or_404(sed.journal(self.get_subsystem()), pk=int(request.GET["xml"]))
            return HttpResponse(msg.payload.get("xml", ""), content_type="application/xml; charset=utf-8")
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        sub = self.get_subsystem()
        try:
            if action == "exchange":
                self.require("change")
                s = sed.exchange(sub, request.user)
                messages.success(request, f"Обмен выполнен: отправлено пакетов {s['sent']}, получено {s['received']} "
                                          f"(входящих документов {s['incoming']}, регистраций {s['registered']}, "
                                          f"отказов {s['refused']}), ошибок {s['errors'] + s['failed']}.")
            elif action == "demo_incoming":
                self.require("change")
                contract = LeaseContract.objects.filter(subsystem=sub, status=LeaseContract.Status.ACTIVE).order_by("?").first()
                sed.demo_incoming(sub, contract=contract)
                s = sed.exchange(sub, request.user)
                messages.success(request, f"Эмулятор СЭД прислал входящий документ; зарегистрировано входящих: {s['incoming']}.")
            elif action == "retry":
                self.require("change")
                msg = get_object_or_404(sed.journal(sub), pk=request.POST.get("message") or 0)
                sed.retry(msg)
                messages.info(request, f"Повторная отправка: {msg.get_status_display().lower()}.")
            elif action == "settings":
                self.require("delete")
                form = self.get_form(request.POST)
                if not form.is_valid():
                    messages.error(request, "Проверьте настройки: " + "; ".join(f"{form.fields[k].label}: {v[0]}" for k, v in form.errors.items()
                                                                               if k in form.fields))
                    return redirect(request.path)
                d = form.cleaned_data
                ep = self.get_ep()
                ep.is_active, ep.max_retries = d["is_active"], d["max_retries"]
                ep.config = {**ep.config, "transport": d["transport"], "folder": d["folder"].strip(), "org_name": d["org_name"],
                             "org_uid": d["org_uid"].strip(), "peer_name": d["peer_name"],
                             "default_assignee": d["default_assignee"].pk if d["default_assignee"] else None,
                             "service_user": d["service_user"].pk if d["service_user"] else None}
                ep.save(update_fields=["is_active", "max_retries", "config"])
                messages.success(request, "Настройки обмена сохранены.")
        except ERRORS as exc:
            messages.error(request, str(exc))
        return redirect(request.get_full_path())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        ep = self.get_ep()
        g = self.request.GET
        qs = sed.journal(sub, {k: g.get(k, "") for k in ("direction", "status", "packet")})
        stats = dict(sed.journal(sub).order_by().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
        page = qs[:200]
        doc_ids = {m.payload.get("document") for m in page if m.payload.get("document")}
        docs = {d.pk: d for d in PropertyDocument.objects.filter(pk__in=doc_ids).select_related("correspondence")}
        rows = [(m, docs.get(m.payload.get("document"))) for m in page]
        ctx.update(
            page_title="Обмен с СЭД", ep=ep, rows=rows, form=self.get_form(), stats=stats,
            statuses=IntegrationMessage.Status.choices, packets=(sed.DOCUMENT, sed.NOTIFICATION, sed.ACK), filters=g,
            in_folder=len(list(Path(ep.config["folder"], "from_sed").glob("*.xml"))) if Path(ep.config["folder"]).exists() else 0,
            overdue=sed.overdue_incoming(sub).count(), is_emulator=ep.config.get("transport") == "emulator",
            can_change=self.can("change"), can_admin=self.can("delete"),
        )
        return ctx


# --- маршруты согласования ------------------------------------------------------------------

ROUTE_ROWS = 6


class RoutesView(DocsView, TemplateView):
    template_name = "property/document_routes.html"

    def post(self, request, *args, **kwargs):
        self.require("delete")
        sub = self.get_subsystem()
        p = request.POST
        if p.get("action") == "toggle":
            route = get_object_or_404(BPMTemplate, subsystem=sub, code__startswith=pd.ROUTE_PREFIX, pk=p.get("route") or 0)
            route.is_active = not route.is_active
            route.save(update_fields=["is_active"])
            return redirect(request.path)
        name = (p.get("name") or "").strip()
        steps = []
        for i in range(1, ROUTE_ROWS + 1):
            uid = p.get(f"user_{i}")
            if uid and uid.isdigit() and _users().filter(pk=int(uid)).exists():
                steps.append({"id": f"s{i}", "name": (p.get(f"step_{i}") or f"Этап {i}").strip()[:255], "assignee_id": int(uid)})
        if not name or not steps:
            messages.error(request, "Укажите название маршрута и хотя бы одного согласующего.")
            return redirect(request.path)
        pk = p.get("route")
        if pk and pk.isdigit():
            route = get_object_or_404(BPMTemplate, subsystem=sub, code__startswith=pd.ROUTE_PREFIX, pk=int(pk))
            route.name, route.steps = name[:255], steps
            route.save(update_fields=["name", "steps"])
        else:
            n = BPMTemplate.objects.filter(subsystem=sub, code__startswith=pd.ROUTE_PREFIX).count() + 1
            code = f"{pd.ROUTE_PREFIX}-{n}"
            while BPMTemplate.objects.filter(subsystem=sub, code=code).exists():
                n += 1
                code = f"{pd.ROUTE_PREFIX}-{n}"
            BPMTemplate.objects.create(subsystem=sub, code=code, name=name[:255], steps=steps,
                                       description="Маршрут согласования документов контура «Имущество»")
        messages.success(request, f"Маршрут «{name}» сохранён.")
        return redirect(request.path)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        routes = list(BPMTemplate.objects.filter(subsystem=sub, code__startswith=pd.ROUTE_PREFIX).order_by("name"))
        users = {u.pk: u for u in _users()}
        usage = dict(PropertyDocument.objects.filter(subsystem=sub, route__isnull=False)
                     .values_list("route").annotate(n=Count("pk")).values_list("route", "n"))
        for r in routes:
            r.step_rows = [(s.get("name"), users.get(s.get("assignee_id"))) for s in r.steps or []]
            r.usage = usage.get(r.pk, 0)
        edit = next((r for r in routes if str(r.pk) == self.request.GET.get("edit")), None)
        rows = []
        for i in range(1, ROUTE_ROWS + 1):
            s = (edit.steps[i - 1] if edit and i <= len(edit.steps or []) else {})
            rows.append({"i": i, "name": s.get("name", ""), "user": s.get("assignee_id")})
        ctx.update(page_title="Маршруты согласования", routes=routes, edit=edit, rows=rows, users=list(users.values()),
                   can_admin=self.can("delete"))
        return ctx


def object_documents(obj) -> list:
    return list(obj.documents.select_related("correspondence").order_by("-created_at")[:50])


def contract_documents(contract) -> list:
    return list(PropertyDocument.objects.filter(Q(contract=contract) | Q(claim__contract=contract))
                .select_related("correspondence").distinct().order_by("-created_at")[:50])


def new_document_url(**params) -> str:
    return reverse("property-document-create") + "?" + urlencode(params)

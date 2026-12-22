"""Шаблоны печатных форм (P12): образец на демо-данных, проверка загружаемого DOCX, редакции и возврат."""

from __future__ import annotations

import io
import zipfile
from datetime import timedelta

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from delayu.models import (
    Claim,
    Lawsuit,
    LeaseContract,
    Payment,
    PaymentRefund,
    PrintTemplate,
    PrintTemplateRevision,
    PropertyObject,
    PropertyPrevRecordCase,
)
from delayu.services import property_templates as pt
from delayu.services.docx_render import (
    FOR_RE,
    PLACEHOLDER_RE,
    W_NS,
    TemplateError,
    _paragraph_text,
    resolve,
)

MAX_SIZE = 5 * 1024 * 1024


class TemplateAdminError(ValueError):
    pass


class NoSample(Exception):
    pass


# --- Образцы: формирование настоящим генератором на данных подсистемы ---------------------------

def _first(qs):
    obj = qs.first()
    if obj is None:
        raise NoSample
    return obj


def _extract(subsystem):
    from delayu.services.property_extract import render_extract

    today = timezone.localdate()
    objs = list(PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
                                              included_at__lte=today).order_by("reg_number")[:2])
    if not objs:
        raise NoSample
    return render_extract(subsystem, "ОБРАЗЕЦ", today, objs, "Получатель (образец)", "Проверка шаблона")


def _reconciliation(subsystem):
    from delayu.services.property_settlement import reconciliation_docx

    contract = _first(LeaseContract.objects.filter(subsystem=subsystem, accruals__isnull=False).distinct().order_by("number"))
    today = timezone.localdate()
    return reconciliation_docx(contract, today.replace(month=1, day=1), today)


def _claim(subsystem):
    from delayu.services.property_claims import claim_docx

    return claim_docx(_first(Claim.objects.filter(subsystem=subsystem).order_by("pk")))


def _lawsuit(subsystem):
    from delayu.services.property_claims import lawsuit_docx

    return lawsuit_docx(_first(Lawsuit.objects.filter(subsystem=subsystem).order_by("pk")))


def _rent_notice(subsystem):
    from delayu.services.property_reports import rent_changes, rent_notice_docx

    today = timezone.localdate()
    changes = rent_changes(subsystem, today - timedelta(days=730), today + timedelta(days=366))
    if changes:
        return rent_notice_docx(subsystem, changes[0])
    from delayu.services.property_accrual import AccrualError, annual_amount
    from delayu.services.property_formula import FormulaError

    contract = _first(LeaseContract.objects.filter(subsystem=subsystem, status=LeaseContract.Status.ACTIVE,
                                                   obligations__isnull=False).distinct().order_by("number"))
    rows = []
    for ob in contract.obligations.all():
        try:
            amount, _ = annual_amount(ob, today)
        except (AccrualError, FormulaError, ArithmeticError, KeyError):
            continue
        rows.append({"kind": ob.get_kind_display(), "old": amount, "new": amount, "delta": amount - amount})
    if not rows:
        raise NoSample
    return rent_notice_docx(subsystem, {"contract": contract, "effective_from": today, "rows": rows,
                                        "reasons": ["образец"]})


def _prev(code):
    def build(subsystem):
        from delayu.services.property_prev_records import case_context

        case = _first(PropertyPrevRecordCase.objects.filter(subsystem=subsystem).order_by("-candidate_id", "pk"))
        return pt.render(subsystem, code, case_context(case))

    return build


def _prev_summary(subsystem):
    from delayu.services.property_prev_records import summary_docx

    return summary_docx(subsystem)


def _payment_query(subsystem):
    from delayu.services.property_payment_forms import payment_query_docx

    qs = Payment.objects.filter(subsystem=subsystem).order_by("-date", "-pk")
    payment = qs.filter(status=Payment.Status.UNALLOCATED).first() or _first(qs)
    return payment_query_docx(payment)


def _refund(builder_name):
    def build(subsystem):
        from delayu.services import property_payment_forms as forms

        refund = _first(PaymentRefund.objects.filter(payment__subsystem=subsystem).select_related("payment").order_by("-pk"))
        return getattr(forms, builder_name)(refund)

    return build


def _casework(code: str, model_name: str, service: str, context_fn: str = "document_context"):
    """Образец по последнему делу модуля: контекст берётся у сервиса модуля."""
    def build(subsystem):
        from importlib import import_module

        from django.apps import apps

        model = apps.get_model("delayu", model_name)
        obj = _first(model.objects.filter(subsystem=subsystem).order_by("-pk"))
        context = getattr(import_module(f"delayu.services.{service}"), context_fn)(obj)
        return pt.render(subsystem, code, context)

    return build


def _preemptive_offer(subsystem):
    from delayu.models_property_trades import PrivatizationItem
    from delayu.services.property_trades import offer_context

    item = _first(PrivatizationItem.objects.filter(plan__subsystem=subsystem, buyer__isnull=False).order_by("-pk"))
    return pt.render(subsystem, "preemptive_offer", offer_context(item))


SAMPLES = {
    "property_extract": _extract,
    "property_payment_query": _payment_query,
    "property_refund_request": _refund("refund_request_docx"),
    "property_payment_order": _refund("payment_order_docx"),
    "property_reconciliation": _reconciliation,
    "property_rent_notice": _rent_notice,
    "property_claim": _claim,
    "property_lawsuit": _lawsuit,
    "prev518_decision": _prev("prev518_decision"),
    "prev518_notice": _prev("prev518_notice"),
    "prev518_rosreestr": _prev("prev518_rosreestr"),
    "prev518_inspection": _prev("prev518_inspection"),
    "prev518_summary": _prev_summary,
    "decision_act": _casework("decision_act", "PropertyDecision", "property_decisions"),
    "auction_notice": _casework("auction_notice", "Auction", "property_trades", "auction_context"),
    "auction_protocol": _casework("auction_protocol", "Auction", "property_trades", "auction_context"),
    "privatization_report": _casework("privatization_report", "PrivatizationPlan", "property_trades", "plan_report"),
    "preemptive_offer": _preemptive_offer,
    "control_act": _casework("control_act", "ControlEvent", "property_control"),
    "control_prescription": _casework("control_prescription", "ControlEvent", "property_control", "prescription_context"),
    "appeal_answer": _casework("appeal_answer", "PropertyAppeal", "property_appeals"),
}


def _check_code(code: str) -> None:
    if code not in pt.BUILTIN:
        raise TemplateAdminError("Неизвестная печатная форма")


def sample(subsystem, code: str, content: bytes | None = None) -> tuple[bytes, dict | None]:
    """Формирует документ по шаблону (текущему или переданному) на данных подсистемы; возвращает (docx, контекст)."""
    _check_code(code)
    with pt.trial(code, content) as state:
        try:
            result = SAMPLES[code](subsystem)
        except NoSample:
            source = content if content is not None else pt.template_bytes(subsystem, code)
            context = {**pt.DEFAULT_SIGNER}
            return pt.render_docx(source, context), None
    return result, state["context"]


# --- Метки -----------------------------------------------------------------------------------

def _text(content: bytes) -> str:
    from docx import Document

    document = Document(io.BytesIO(content))
    parts = [_paragraph_text(p) for p in document.element.body.iter(f"{W_NS}p")]
    for section in document.sections:
        for part in (section.header, section.footer):
            if part is not None and not part.is_linked_to_previous:
                parts += [_paragraph_text(p) for p in part._element.iter(f"{W_NS}p")]
    return "\n".join(parts)


def labels(content: bytes) -> list[str]:
    text = _text(content)
    found = {m.group(1) for m in PLACEHOLDER_RE.finditer(text)}
    found |= {m.group(2) for m in FOR_RE.finditer(text)}
    return sorted(found)


def unknown_labels(content: bytes, context: dict) -> list[str]:
    """Метки, которых нет в данных генератора (с учётом переменных циклов)."""
    text = _text(content)
    loops = {m.group(1): m.group(2) for m in FOR_RE.finditer(text)}
    unknown = []
    for m in PLACEHOLDER_RE.finditer(text):
        path = m.group(1)
        head, _, rest = path.partition(".")
        if head in loops:
            items = resolve(loops[head], context) or []
            if not items or not rest or isinstance(items, (str, bytes)):
                continue
            if not _has(items[0], rest):
                unknown.append(path)
        elif not _has(context, path):
            unknown.append(path)
    return sorted(set(unknown))


def _has(data, path: str) -> bool:
    value = data
    for part in path.split("."):
        if isinstance(value, dict):
            if part not in value:
                return False
            value = value[part]
        elif hasattr(value, part):
            value = getattr(value, part)
        else:
            return False
    return True


def context_labels(context: dict | None, prefix: str = "") -> list[tuple[str, str]]:
    """Плоский список доступных меток (готовый текст для вставки) с примером значения — подсказка редактору шаблона."""
    if not context:
        return []
    out = []
    for key, value in context.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            out += context_labels(value, f"{path}.")
        elif isinstance(value, (list, tuple)):
            example = value[0] if value else None
            out.append((f"{{% for x in {path} %}}", f"список, {len(value)} строк"))
            if isinstance(example, dict):
                out += [(f"{{{{ x.{k} }}}}", _short(v)) for k, v in example.items() if not isinstance(v, (dict, list))]
        else:
            out.append((f"{{{{ {path} }}}}", _short(value)))
    return out


def _short(value) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= 80 else text[:77] + "…"


# --- Загрузка, редакции, возврат ---------------------------------------------------------------

def template_for(subsystem, code: str) -> PrintTemplate:
    _check_code(code)
    pt.ensure_property_templates(subsystem)
    return PrintTemplate.objects.get(subsystem=subsystem, code=code)


def validate(subsystem, code: str, content: bytes) -> list[str]:
    """Проверяет DOCX: открывается, блоки условий и циклов корректны, документ формируется. Возвращает предупреждения."""
    if len(content) > MAX_SIZE:
        raise TemplateAdminError("Файл больше 5 МБ")
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise TemplateAdminError("Файл не является документом Word (DOCX)")
    try:
        _text(content)
    except Exception as exc:
        raise TemplateAdminError("Файл не открывается как документ Word (DOCX)") from exc
    try:
        _, context = sample(subsystem, code, content)
    except TemplateError as exc:
        raise TemplateAdminError(f"Ошибка в шаблоне: {exc}") from exc
    except Exception as exc:
        raise TemplateAdminError(f"Документ по шаблону не формируется: {exc}") from exc
    warnings = []
    if context is None:
        warnings.append("В подсистеме нет данных для образца — проверена только структура шаблона.")
    else:
        unknown = unknown_labels(content, context)
        if unknown:
            warnings.append("Метки не найдены в данных формы и будут пустыми: " + ", ".join(unknown))
    if not labels(content):
        warnings.append("В шаблоне нет ни одной метки {{ … }} — документ будет одинаковым для всех.")
    return warnings


def _keep_revision(tpl: PrintTemplate, user, note: str) -> None:
    if not tpl.template_file:
        return
    try:
        with tpl.template_file.open("rb") as fh:
            data = fh.read()
    except OSError:
        return
    rev = PrintTemplateRevision(template=tpl, note=note[:512], author=user)
    rev.file.save(f"{tpl.code}_{timezone.now():%Y%m%d%H%M%S}.docx", ContentFile(data), save=False)
    rev.save()


def _store(tpl: PrintTemplate, content: bytes) -> None:
    tpl.template_file.save(f"{tpl.subsystem.code}_{tpl.code}.docx", ContentFile(content), save=False)
    tpl.is_active = True
    tpl.save()


@transaction.atomic
def upload(subsystem, code: str, content: bytes, *, user, note: str = "") -> list[str]:
    warnings = validate(subsystem, code, content)
    tpl = template_for(subsystem, code)
    _keep_revision(tpl, user, f"Заменена загрузкой{f': {note}' if note else ''}")
    _store(tpl, content)
    return warnings


@transaction.atomic
def reset(subsystem, code: str, *, user) -> None:
    tpl = template_for(subsystem, code)
    _keep_revision(tpl, user, "Заменена встроенной редакцией")
    _store(tpl, pt.BUILTIN[code][1]())


@transaction.atomic
def restore(revision: PrintTemplateRevision, *, user) -> list[str]:
    tpl = revision.template
    with revision.file.open("rb") as fh:
        content = fh.read()
    warnings = validate(tpl.subsystem, tpl.code, content)
    _keep_revision(tpl, user, f"Заменена возвратом редакции от {timezone.localtime(revision.created_at):%d.%m.%Y %H:%M}")
    _store(tpl, content)
    return warnings


def current_bytes(subsystem, code: str) -> bytes:
    _check_code(code)
    return pt.template_bytes(subsystem, code)


def is_customized(subsystem, code: str) -> bool:
    """Отличается ли действующий шаблон от встроенного по тексту."""
    try:
        return _text(current_bytes(subsystem, code)) != _text(pt.BUILTIN[code][1]())
    except Exception:  # noqa: BLE001 — повреждённый файл считаем изменённым
        return True


def overview(subsystem) -> list[dict]:
    pt.ensure_property_templates(subsystem)
    templates = {t.code: t for t in PrintTemplate.objects.filter(subsystem=subsystem, code__in=list(pt.BUILTIN))}
    rows = []
    for code, (name, _) in pt.BUILTIN.items():
        tpl = templates.get(code)
        revisions = tpl.property_revisions.order_by("-created_at") if tpl else PrintTemplateRevision.objects.none()
        last = revisions.first()
        rows.append({"code": code, "name": name, "template": tpl, "customized": is_customized(subsystem, code),
                     "revisions": revisions.count(), "changed_at": last.created_at if last else None})
    return rows

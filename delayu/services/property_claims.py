"""Претензионно-исковая работа: реестр должников, претензии, иски, решения, исполнение, реструктуризация, отчёт."""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from delayu.models_property import PropertyCounter, PropertySubject
from delayu.models_property_claims import (
    Claim,
    ClaimBatch,
    CourtDecision,
    CourtHearing,
    DebtorList,
    DebtorSnapshot,
    Enforcement,
    EnforcementEvent,
    Lawsuit,
    Restructuring,
    RestructuringItem,
)
from delayu.models_property_contracts import (
    FinancialObligation,
    LeaseContract,
    PropertyAccrual,
)
from delayu.models_property_payments import PaymentAllocation
from delayu.services.docx_render import money
from delayu.services.property_debt import LIVE, contract_balance, with_debt
from delayu.services.property_penalty import (
    PenaltyError,
    compute,
    schedule_on,
    unpaid_on,
)
from delayu.services.property_settlement import GROUPS

ZERO = Decimal(0)
CENT = Decimal("0.01")
CLAIM_DUE_DAYS = 30
REPEAT_CLAIM_DAYS = 60


class ClaimError(ValueError):
    pass


def _r(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _next(subsystem, key: str, prefix: str, year: int) -> str:
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(subsystem=subsystem, key=f"{key}:{year}")
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"{prefix}-{year}-{counter.value:04d}"


def group_of(kind: str) -> str:
    for code, (_, kinds) in GROUPS.items():
        if kind in kinds:
            return code
    return ""


# --- задолженность на дату -----------------------------------------------------------------

def penalty_on(contract: LeaseContract, on_date: date, schedules: dict | None = None) -> dict:
    """Пени на дату без записи начислений: расчёт по правилу + перенесённые и судебные корректировки − оплачено."""
    computed, rows = ZERO, []
    for ob in contract.obligations.select_related("penalty_rule", "contract__subsystem"):
        if ob.penalty_rule_id:
            result = compute(ob, on_date, debts=(schedules or {}).get(ob.pk))
            computed += result["amount"]
            rows += result["rows"]
    extra = contract.accruals.filter(
        kind__in=[PropertyAccrual.Kind.OPENING_PENALTY, PropertyAccrual.Kind.PENALTY_COURT], due_date__lte=on_date,
    ).aggregate(s=Sum("amount"))["s"] or ZERO
    paid = PaymentAllocation.objects.filter(
        contract=contract, cancelled_at__isnull=True, kind=PaymentAllocation.Kind.PENALTY, payment__date__lte=on_date,
    ).aggregate(s=Sum("amount"))["s"] or ZERO
    gross = _r(computed + extra)
    return {"computed": _r(computed), "extra": extra, "gross": gross, "paid": paid, "net": gross - paid, "rows": rows}


def debt_on(contract: LeaseContract, on_date: date, *, with_penalty: bool = True) -> dict:
    """Долг и пени на дату, непогашенные периоды и дата начала просрочки."""
    balance = contract_balance(contract, on_date)
    unpaid, schedules = [], {}
    for ob in contract.obligations.exclude(kind=FinancialObligation.Kind.COURT):
        schedules[ob.pk] = schedule_on(ob, on_date)
        unpaid += unpaid_on(ob, on_date, schedules[ob.pk])
    unpaid.sort(key=lambda r: r["due"])
    overdue = [r for r in unpaid if r["due"] < on_date]
    since = overdue[0]["due"] + timedelta(days=1) if overdue else None
    pen = penalty_on(contract, on_date, schedules) if with_penalty else {"net": ZERO}
    last = PaymentAllocation.objects.filter(contract=contract, cancelled_at__isnull=True, payment__date__lte=on_date) \
        .order_by("-payment__date").values_list("payment__date", flat=True).first()
    return {
        "debt": balance["debt"], "penalty": pen["net"], "penalty_detail": pen, "unpaid": unpaid,
        "overdue_since": since, "overdue_days": (on_date - since).days + 1 if since else 0, "last_payment": last,
    }


def debtor_candidates(subsystem, on_date: date, *, min_debt: Decimal = ZERO, group: str = "",
                      contract_kind: str = "", q: str = ""):
    """Договоры с долгом на дату (SQL), по убыванию долга — без расчёта пени и периодов просрочки."""
    contracts = (LeaseContract.objects.filter(subsystem=subsystem, status__in=LIVE)
                 .exclude(kind=LeaseContract.Kind.FREE_USE).select_related("tenant"))
    if group in GROUPS:
        contracts = contracts.filter(kind__in=GROUPS[group][1])
    if contract_kind:
        contracts = contracts.filter(kind=contract_kind)
    if q:
        contracts = contracts.filter(Q(number__icontains=q) | Q(tenant__name__icontains=q) | Q(tenant__inn=q))
    first_due = (PropertyAccrual.objects.filter(contract=OuterRef("pk")).order_by("due_date")
                 .values("due_date")[:1])
    debt_filter = {"debt_on_date__gte": min_debt} if min_debt > 0 else {"debt_on_date__gt": 0}
    return (with_debt(contracts, on_date).annotate(first_due=Subquery(first_due))
            .filter(first_due__lt=on_date, **debt_filter).order_by("-debt_on_date", "number"))


def debtor_row(contract: LeaseContract, on_date: date) -> dict:
    try:
        info = debt_on(contract, on_date)
    except PenaltyError as exc:
        info = {**debt_on(contract, on_date, with_penalty=False), "penalty_error": str(exc)}
    open_claim = contract.claims.filter(status__in=Claim.OPEN).order_by("-date").first()
    active_suit = contract.lawsuits.filter(status__in=Lawsuit.ACTIVE).order_by("-created_at").first()
    return {"contract": contract, "tenant": contract.tenant, "group": group_of(contract.kind), **info,
            "claim": open_claim, "lawsuit": active_suit}


def debtors(subsystem, on_date: date, *, min_debt: Decimal = ZERO, min_days: int = 0, group: str = "",
            contract_kind: str = "", q: str = "") -> list[dict]:
    rows = []
    for c in debtor_candidates(subsystem, on_date, min_debt=min_debt, group=group, contract_kind=contract_kind, q=q):
        row = debtor_row(c, on_date)
        if row["debt"] <= 0 or row["debt"] < min_debt or row["overdue_days"] < min_days:
            continue
        rows.append(row)
    rows.sort(key=lambda r: -r["debt"])
    return rows


def debtors_page(subsystem, on_date: date, *, page: int = 1, per_page: int = 50, min_debt: Decimal = ZERO,
                 group: str = "", contract_kind: str = "", q: str = "") -> dict:
    """Страница реестра: пени и периоды считаются только по договорам страницы, итог долга — одним запросом."""
    from django.core.paginator import Paginator

    candidates = debtor_candidates(subsystem, on_date, min_debt=min_debt, group=group, contract_kind=contract_kind, q=q)
    totals = candidates.order_by().aggregate(n=Count("pk"), debt=Sum("debt_on_date"))
    paginator = Paginator(candidates, per_page, allow_empty_first_page=True)
    paginator.count = totals["n"] or 0
    page_obj = paginator.get_page(page)
    rows = [debtor_row(c, on_date) for c in page_obj.object_list]
    return {"rows": rows, "page_obj": page_obj, "paginator": paginator, "count": totals["n"] or 0,
            "debt": totals["debt"] or ZERO}


@transaction.atomic
def save_debtor_list(subsystem, on_date: date, rows: list[dict], params: dict, user=None) -> DebtorList:
    dl = DebtorList.objects.create(subsystem=subsystem, on_date=on_date, params=params, author=user, count=len(rows),
                                   debt=sum((r["debt"] for r in rows), ZERO), penalty=sum((r["penalty"] for r in rows), ZERO))
    DebtorSnapshot.objects.bulk_create([
        DebtorSnapshot(debtor_list=dl, contract=r["contract"], tenant=r["tenant"], group=r["group"], debt=r["debt"],
                       penalty=r["penalty"], overdue_since=r["overdue_since"], overdue_days=r["overdue_days"],
                       last_payment=r["last_payment"])
        for r in rows
    ])
    return dl


def debtors_xlsx(rows: list[dict], on_date: date) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Должники"
    ws.append([f"Реестр должников на {on_date:%d.%m.%Y}"])
    ws.append(["Договор", "Вид", "Должник", "ИНН", "Основной долг", "Пени", "Всего", "Просрочка с", "Дней",
               "Последняя оплата", "Претензия", "Иск"])
    for r in rows:
        c = r["contract"]
        penalty = f"не рассчитаны: {r['penalty_error']}" if r.get("penalty_error") else float(r["penalty"])
        ws.append([c.number, c.get_kind_display(), r["tenant"].name, r["tenant"].inn, float(r["debt"]), penalty,
                   float(r["debt"] + r["penalty"]), r["overdue_since"], r["overdue_days"], r["last_payment"],
                   r["claim"].number if r["claim"] else "", r["lawsuit"].number if r["lawsuit"] else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- претензии ------------------------------------------------------------------------------

def _calc_payload(info: dict) -> dict:
    return {
        "unpaid": [{"due": r["due"].isoformat(), "period": r["period"], "amount": str(r["amount"]), "rest": str(r["rest"])}
                   for r in info["unpaid"]],
        "penalty_rows": info["penalty_detail"]["rows"],
        "penalty_computed": str(info["penalty_detail"]["computed"]),
        "penalty_extra": str(info["penalty_detail"]["extra"]),
        "penalty_paid": str(info["penalty_detail"]["paid"]),
    }


def _store_doc(subsystem, user, title: str, filename: str, content: bytes):
    from delayu.models_business import DocumentFile

    if user is None:
        return None
    doc = DocumentFile(subsystem=subsystem, title=title[:255], doc_type=DocumentFile.DocType.OUTGOING,
                       content_sha256=hashlib.sha256(content).hexdigest(), uploaded_by=user)
    doc.file.save(filename, ContentFile(content), save=False)
    doc.save()
    return doc


def _subject_ctx(s: PropertySubject) -> dict:
    return {"name": s.name, "inn": s.inn, "kpp": s.kpp, "ogrn": s.ogrn,
            "address": s.postal_address or s.legal_address, "legal_address": s.legal_address}


def _calc_rows(calc: dict) -> tuple[list, list]:
    unpaid = [{"period": r["period"], "due": date.fromisoformat(r["due"]).strftime("%d.%m.%Y"), "rest": money(r["rest"])}
              for r in calc.get("unpaid", [])]
    pen = [{"period": r["period"], "debt": money(r["debt"]), "from": date.fromisoformat(r["from"]).strftime("%d.%m.%Y"),
            "to": date.fromisoformat(r["to"]).strftime("%d.%m.%Y"), "days": r["days"], "rate": r["rate"],
            "amount": money(r["amount"]), "moratorium": "мораторий" if r.get("moratorium") else ""}
           for r in calc.get("penalty_rows", [])]
    return unpaid, pen


def claim_docx(claim: Claim) -> bytes:
    from delayu.services.property_templates import render

    unpaid, pen = _calc_rows(claim.calc)
    c = claim.contract
    return render(claim.subsystem, "property_claim", {
        "number": claim.number, "date": claim.date.strftime("%d.%m.%Y"), "on_date": claim.on_date.strftime("%d.%m.%Y"),
        "tenant": _subject_ctx(claim.tenant),
        "contract": {"number": c.number, "signed_at": c.signed_at.strftime("%d.%m.%Y"), "kind": c.get_kind_display()},
        "debt": money(claim.debt), "penalty": money(claim.penalty), "total": money(claim.total),
        "due_days": claim.due_days, "due_date": claim.due_date.strftime("%d.%m.%Y"),
        "overdue_since": claim.overdue_since.strftime("%d.%m.%Y") if claim.overdue_since else "",
        "unpaid": unpaid, "penalty_rows": pen,
    })


@transaction.atomic
def create_claim(contract: LeaseContract, *, on_date: date, claim_date: date | None = None, due_days: int = CLAIM_DUE_DAYS,
                 delivery: str = Claim.Delivery.POST, user=None, batch: ClaimBatch | None = None, register: bool = True,
                 note: str = "") -> Claim:
    from delayu.services.property_ops_legal import claims_allowed

    if not claims_allowed(contract.tenant):
        raise ClaimError(f"Претензии заблокированы: действует наблюдение за {contract.tenant.name}")
    info = debt_on(contract, on_date)
    if info["debt"] <= 0 and info["penalty"] <= 0:
        raise ClaimError(f"По договору {contract.number} нет задолженности на {on_date:%d.%m.%Y}")
    claim_date = claim_date or timezone.localdate()
    claim = Claim.objects.create(
        subsystem=contract.subsystem, number=_next(contract.subsystem, "claim", "ПР", claim_date.year), date=claim_date,
        contract=contract, tenant=contract.tenant, batch=batch, on_date=on_date, debt=max(info["debt"], ZERO),
        penalty=max(info["penalty"], ZERO), overdue_since=info["overdue_since"], due_days=due_days,
        due_date=claim_date + timedelta(days=due_days), delivery=delivery, calc=_calc_payload(info), author=user, note=note,
    )
    content = claim_docx(claim)
    claim.document = _store_doc(contract.subsystem, user, f"Претензия № {claim.number}", f"claim_{claim.number}.docx", content)
    if register and user is not None:
        from delayu.models import Correspondence
        from delayu.services.correspondence import register_correspondence

        claim.correspondence = register_correspondence(
            subsystem=contract.subsystem, user=user, direction=Correspondence.Direction.OUT,
            subject=f"Претензия № {claim.number} по договору {contract.number}", counterparty=contract.tenant.name[:255],
            reg_date=claim_date,
        )
    claim.save(update_fields=["document", "correspondence"])
    from delayu.services.property_docs import from_claim

    from_claim(claim, user)
    return claim


def mass_claims(subsystem, contracts: list[LeaseContract], *, on_date: date, due_days: int = CLAIM_DUE_DAYS,
                delivery: str = Claim.Delivery.POST, user=None, min_total: Decimal = ZERO) -> ClaimBatch:
    """Претензии по списку договоров; договоры с действующей претензией (до REPEAT_CLAIM_DAYS дней) или иском пропускаются."""
    batch = ClaimBatch.objects.create(subsystem=subsystem, on_date=on_date, author=user)
    skipped, count, total = [], 0, ZERO
    recent = timezone.localdate() - timedelta(days=REPEAT_CLAIM_DAYS)
    for contract in contracts:
        if contract.claims.filter(status__in=Claim.WAITING, date__gte=recent).exists():
            skipped.append({"contract": contract.number, "reason": "Действующая претензия, срок ответа не истёк"})
            continue
        if contract.lawsuits.filter(status__in=Lawsuit.ACTIVE).exists():
            skipped.append({"contract": contract.number, "reason": "Идёт судебное разбирательство"})
            continue
        try:
            claim = create_claim(contract, on_date=on_date, due_days=due_days, delivery=delivery, user=user, batch=batch)
        except (ClaimError, PenaltyError) as exc:
            skipped.append({"contract": contract.number, "reason": str(exc)})
            continue
        if claim.total < min_total:
            skipped.append({"contract": contract.number, "reason": f"Сумма {money(claim.total)} меньше порога"})
            claim.documents.all().delete()
            if claim.correspondence_id:
                claim.correspondence.delete()
            claim.delete()
            continue
        count += 1
        total += claim.total
    batch.count, batch.total, batch.skipped = count, total, skipped
    batch.save(update_fields=["count", "total", "skipped"])
    return batch


def batch_zip(batch: ClaimBatch) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for claim in batch.claims.select_related("contract", "tenant"):
            zf.writestr(f"Претензия_{claim.number}_{claim.contract.number.replace('/', '-')}.docx", claim_docx(claim))
        zf.writestr("Реестр_отправки.xlsx", mail_registry_xlsx(list(batch.claims.select_related("contract", "tenant"))))
    return buf.getvalue()


def mail_registry_xlsx(claims: list[Claim]) -> bytes:
    """Реестр почтовых отправлений: адресат, адрес, исходящий номер, почтовый идентификатор."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Реестр отправки"
    ws.append(["№", "Претензия", "Исходящий", "Адресат", "ИНН", "Почтовый адрес", "Договор", "Сумма требований",
               "Способ", "ШПИ"])
    for i, c in enumerate(claims, start=1):
        ws.append([i, c.number, c.correspondence.reg_number if c.correspondence_id else "", c.tenant.name, c.tenant.inn,
                   c.tenant.postal_address or c.tenant.legal_address, c.contract.number, float(c.total),
                   c.get_delivery_display(), c.tracking])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@transaction.atomic
def mark_sent(claim: Claim, *, sent_at: date, tracking: str = "", delivery: str | None = None) -> Claim:
    if claim.status not in (Claim.Status.DRAFT, Claim.Status.SENT):
        raise ClaimError("Отметка об отправке возможна только для проекта претензии")
    claim.status, claim.sent_at, claim.tracking = Claim.Status.SENT, sent_at, tracking.strip()
    if delivery:
        claim.delivery = delivery
    claim.due_date = sent_at + timedelta(days=claim.due_days)
    claim.save(update_fields=["status", "sent_at", "tracking", "delivery", "due_date"])
    if claim.correspondence_id:
        from delayu.models import Correspondence

        Correspondence.objects.filter(pk=claim.correspondence_id).update(status=Correspondence.Status.SENT)
    claim.documents.filter(status="registered").update(status="sent")
    return claim


def mark_delivered(claim: Claim, *, delivered_at: date) -> Claim:
    if claim.status not in Claim.WAITING:
        raise ClaimError("Претензия не направлена")
    claim.status, claim.delivered_at = Claim.Status.DELIVERED, delivered_at
    claim.save(update_fields=["status", "delivered_at"])
    return claim


def record_answer(claim: Claim, *, answered_at: date, answer: str) -> Claim:
    if claim.status not in Claim.WAITING:
        raise ClaimError("Претензия не направлена")
    claim.status, claim.answered_at, claim.answer = Claim.Status.ANSWERED, answered_at, answer.strip()
    claim.save(update_fields=["status", "answered_at", "answer"])
    return claim


def cancel_claim(claim: Claim, *, reason: str) -> Claim:
    if claim.status in (Claim.Status.LAWSUIT, Claim.Status.PAID):
        raise ClaimError("Претензия исполнена или передана в суд")
    claim.status = Claim.Status.CANCELLED
    claim.note = (f"{claim.note}; " if claim.note else "") + f"Отозвана: {reason}"[:400]
    claim.save(update_fields=["status", "note"])
    claim.documents.exclude(status__in=("sent", "executed")).update(status="cancelled", execution_note=f"Аннулирован: {reason}"[:500])
    return claim


def paid_since(contract: LeaseContract, day: date) -> Decimal:
    return PaymentAllocation.objects.filter(contract=contract, cancelled_at__isnull=True, payment__date__gt=day) \
        .aggregate(s=Sum("amount"))["s"] or ZERO


def check_claim(claim: Claim, today: date | None = None) -> Claim:
    """Исполнение: оплаты после даты расчёта; по истечении срока — «исполнена», «частично» или «не исполнена»."""
    today = today or timezone.localdate()
    if claim.status not in (*Claim.WAITING, Claim.Status.PARTIAL, Claim.Status.EXPIRED):
        return claim
    paid = paid_since(claim.contract, claim.on_date)
    claim.paid_after, claim.checked_at = paid, today
    if paid >= claim.total:
        claim.status = Claim.Status.PAID
    elif today > claim.due_date:
        claim.status = Claim.Status.PARTIAL if paid > 0 else Claim.Status.EXPIRED
    claim.save(update_fields=["paid_after", "checked_at", "status"])
    return claim


def check_claims(subsystem, today: date | None = None) -> dict:
    stats = {"checked": 0, "paid": 0, "expired": 0, "partial": 0}
    for claim in Claim.objects.filter(subsystem=subsystem, status__in=(*Claim.WAITING, Claim.Status.PARTIAL,
                                                                          Claim.Status.EXPIRED)).select_related("contract"):
        before = claim.status
        check_claim(claim, today)
        stats["checked"] += 1
        if claim.status != before and claim.status in ("paid", "expired", "partial"):
            stats[claim.status] += 1
    return stats


# --- государственная пошлина (НК РФ ст. 333.19, 333.21 в ред. Федерального закона от 08.08.2024 № 259-ФЗ) -------

ARBITRATION_SCALE = [  # (до суммы включительно, фиксированная часть, процент, порог)
    (Decimal(100_000), Decimal(10_000), Decimal(0), Decimal(0)),
    (Decimal(1_000_000), Decimal(10_000), Decimal(5), Decimal(100_000)),
    (Decimal(10_000_000), Decimal(55_000), Decimal(3), Decimal(1_000_000)),
    (Decimal(50_000_000), Decimal(325_000), Decimal(1), Decimal(10_000_000)),
    (None, Decimal(725_000), Decimal("0.5"), Decimal(50_000_000)),
]
ARBITRATION_MAX = Decimal(10_000_000)
GENERAL_SCALE = [
    (Decimal(100_000), Decimal(4_000), Decimal(0), Decimal(0)),
    (Decimal(300_000), Decimal(4_000), Decimal(3), Decimal(100_000)),
    (Decimal(500_000), Decimal(10_000), Decimal("2.5"), Decimal(300_000)),
    (Decimal(1_000_000), Decimal(15_000), Decimal(2), Decimal(500_000)),
    (Decimal(3_000_000), Decimal(25_000), Decimal(1), Decimal(1_000_000)),
    (Decimal(8_000_000), Decimal(45_000), Decimal("0.7"), Decimal(3_000_000)),
    (Decimal(24_000_000), Decimal(80_000), Decimal("0.35"), Decimal(8_000_000)),
    (Decimal(50_000_000), Decimal(136_000), Decimal("0.3"), Decimal(24_000_000)),
    (None, Decimal(214_000), Decimal("0.15"), Decimal(50_000_000)),
]
GENERAL_MAX = Decimal(900_000)
DUTY_REVISION = date(2024, 9, 8)


def state_duty(price: Decimal, court_kind: str, procedure: str = Lawsuit.Procedure.CLAIM) -> dict:
    """Госпошлина по имущественному требованию; судебный приказ — 50 % от исковой."""
    price = _r(max(price, ZERO))
    arbitration = court_kind == Lawsuit.CourtKind.ARBITRATION
    scale, cap = (ARBITRATION_SCALE, ARBITRATION_MAX) if arbitration else (GENERAL_SCALE, GENERAL_MAX)
    article = "подп. 1 п. 1 ст. 333.21 НК РФ" if arbitration else "подп. 1 п. 1 ст. 333.19 НК РФ"
    for upper, fixed, percent, threshold in scale:
        if upper is None or price <= upper:
            amount = fixed + (price - threshold) * percent / 100 if percent else fixed
            if percent:
                text = f"{money(fixed)} + {percent} % от суммы свыше {money(threshold)}"
            else:
                text = f"фиксированная {money(fixed)} при цене иска до {money(upper)}"
            break
    amount = min(_r(amount), cap)
    if procedure == Lawsuit.Procedure.ORDER:
        amount = _r(amount / 2)
        text += "; заявление о выдаче судебного приказа — 50 %"
    return {"amount": amount, "text": f"{article}: {text}", "article": article}


# --- иски -----------------------------------------------------------------------------------

def default_court(contract: LeaseContract) -> tuple[str, str]:
    if contract.tenant.kind in (PropertySubject.Kind.LEGAL, PropertySubject.Kind.ENTREPRENEUR):
        return Lawsuit.CourtKind.ARBITRATION, "Арбитражный суд Краснодарского края"
    return Lawsuit.CourtKind.GENERAL, "Районный суд г. Краснодара (по месту жительства ответчика)"


def lawsuit_docx(suit: Lawsuit) -> bytes:
    from delayu.services.property_templates import render

    unpaid, pen = _calc_rows(suit.calc)
    c = suit.contract
    return render(suit.subsystem, "property_lawsuit", {
        "court_name": suit.court_name, "defendant": _subject_ctx(suit.defendant),
        "contract": {"number": c.number, "signed_at": c.signed_at.strftime("%d.%m.%Y"), "kind": c.get_kind_display()},
        "on_date": suit.on_date.strftime("%d.%m.%Y"), "debt": money(suit.debt), "penalty": money(suit.penalty),
        "other": money(suit.other), "price": money(suit.price), "duty": money(suit.state_duty),
        "duty_text": suit.calc.get("duty_text", ""), "duty_exempt": suit.duty_exempt,
        "penalty_until_paid": suit.penalty_until_paid, "procedure": suit.get_procedure_display(),
        "claim": ({"number": suit.claim.number, "date": suit.claim.date.strftime("%d.%m.%Y"),
                   "sent_at": suit.claim.sent_at.strftime("%d.%m.%Y") if suit.claim.sent_at else ""}
                  if suit.claim_id else None),
        "unpaid": unpaid, "penalty_rows": pen, "today": timezone.localdate().strftime("%d.%m.%Y"),
    })


@transaction.atomic
def create_lawsuit(contract: LeaseContract, *, on_date: date, claim: Claim | None = None, court_kind: str = "",
                   court_name: str = "", procedure: str = Lawsuit.Procedure.CLAIM, other: Decimal = ZERO,
                   duty_exempt: bool = True, penalty_until_paid: bool = True, lawyer=None, user=None) -> Lawsuit:
    if contract.lawsuits.filter(status__in=Lawsuit.ACTIVE).exclude(status=Lawsuit.Status.ENFORCEMENT).exists():
        raise ClaimError(f"По договору {contract.number} уже идёт судебное разбирательство")
    if claim is not None and claim.contract_id != contract.pk:
        raise ClaimError("Претензия относится к другому договору")
    business = contract.tenant.kind in (PropertySubject.Kind.LEGAL, PropertySubject.Kind.ENTREPRENEUR)
    if claim is None and business:
        claim = contract.claims.exclude(status=Claim.Status.CANCELLED).filter(sent_at__isnull=False) \
            .order_by("-date").first()
        if claim is None:
            raise ClaimError("Для спора с организацией или ИП обязателен претензионный порядок (ч. 5 ст. 4 АПК РФ): "
                             "сначала направьте претензию")
    if claim is not None and business and (claim.sent_at is None or claim.status == Claim.Status.CANCELLED):
        raise ClaimError(f"Претензия № {claim.number} не направлена должнику — претензионный порядок не соблюдён")
    if claim is not None and claim.status in Claim.WAITING and claim.due_date >= timezone.localdate():
        raise ClaimError(f"Срок ответа на претензию № {claim.number} истекает {claim.due_date:%d.%m.%Y}")
    info = debt_on(contract, on_date)
    debt, penalty = max(info["debt"], ZERO), max(info["penalty"], ZERO)
    if debt + penalty <= 0:
        raise ClaimError(f"По договору {contract.number} нет задолженности на {on_date:%d.%m.%Y}")
    auto_kind, auto_name = default_court(contract)
    court_kind = court_kind or auto_kind
    price = debt + penalty + (other or ZERO)
    duty = state_duty(price, court_kind, procedure)
    calc = _calc_payload(info) | {"duty_text": duty["text"]}
    demands = [f"основной долг {money(debt)} руб. по состоянию на {on_date:%d.%m.%Y}",
               f"пени {money(penalty)} руб. по состоянию на {on_date:%d.%m.%Y}"]
    if penalty_until_paid:
        demands.append("пени с даты, следующей за датой расчёта, по день фактической оплаты долга")
    suit = Lawsuit.objects.create(
        subsystem=contract.subsystem, number=_next(contract.subsystem, "lawsuit", "ИСК", on_date.year), claim=claim,
        contract=contract, defendant=contract.tenant, court_kind=court_kind,
        court_name=court_name or (auto_name if court_kind == auto_kind else ""), procedure=procedure, on_date=on_date,
        debt=debt, penalty=penalty, other=other or ZERO, price=price, state_duty=duty["amount"], duty_exempt=duty_exempt,
        penalty_until_paid=penalty_until_paid, demands="Взыскать: " + "; ".join(demands) + ".", lawyer=lawyer or user,
        calc=calc, author=user,
    )
    if claim is not None and claim.status != Claim.Status.LAWSUIT:
        claim.status = Claim.Status.LAWSUIT
        claim.save(update_fields=["status"])
    suit.document = _store_doc(contract.subsystem, user, f"Исковое заявление {suit.number}", f"lawsuit_{suit.number}.docx",
                               lawsuit_docx(suit))
    suit.save(update_fields=["document"])
    return suit


def calc_xlsx(suit_or_claim) -> bytes:
    """Расчёт задолженности и пени — приложение к претензии или иску."""
    from openpyxl import Workbook

    calc = suit_or_claim.calc
    wb = Workbook()
    ws = wb.active
    ws.title = "Долг"
    ws.append([f"Расчёт задолженности по договору {suit_or_claim.contract.number} на {suit_or_claim.on_date:%d.%m.%Y}"])
    ws.append(["Период", "Срок оплаты", "Начислено", "Не оплачено"])
    for r in calc.get("unpaid", []):
        ws.append([r["period"], date.fromisoformat(r["due"]), float(Decimal(r["amount"])), float(Decimal(r["rest"]))])
    ws.append(["Итого основной долг", "", "", float(suit_or_claim.debt)])
    ws2 = wb.create_sheet("Пени")
    ws2.append(["Период долга", "Сумма долга", "С", "По", "Дней", "Ставка в день", "Мораторий", "Пени"])
    for r in calc.get("penalty_rows", []):
        ws2.append([r["period"], float(Decimal(r["debt"])), date.fromisoformat(r["from"]), date.fromisoformat(r["to"]),
                    r["days"], float(Decimal(r["rate"])), "да" if r.get("moratorium") else "", float(Decimal(r["amount"]))])
    ws2.append(["Рассчитано пени", "", "", "", "", "", "", float(Decimal(calc.get("penalty_computed", "0")))])
    ws2.append(["Перенесено / корректировки", "", "", "", "", "", "", float(Decimal(calc.get("penalty_extra", "0")))])
    ws2.append(["Оплачено пени", "", "", "", "", "", "", -float(Decimal(calc.get("penalty_paid", "0")))])
    ws2.append(["Пени к взысканию", "", "", "", "", "", "", float(suit_or_claim.penalty)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def file_lawsuit(suit: Lawsuit, *, filed_at: date, case_number: str = "") -> Lawsuit:
    if suit.status != Lawsuit.Status.PREPARING:
        raise ClaimError("Иск уже подан")
    suit.status, suit.filed_at = Lawsuit.Status.FILED, filed_at
    if case_number:
        suit.case_number = case_number.strip()
    suit.save(update_fields=["status", "filed_at", "case_number"])
    return suit


def accept_lawsuit(suit: Lawsuit, *, accepted_at: date, case_number: str) -> Lawsuit:
    if suit.status not in (Lawsuit.Status.FILED, Lawsuit.Status.PREPARING):
        raise ClaimError("Иск не на стадии подачи")
    if not case_number.strip():
        raise ClaimError("Укажите номер дела")
    suit.status, suit.accepted_at, suit.case_number = Lawsuit.Status.ACCEPTED, accepted_at, case_number.strip()
    suit.save(update_fields=["status", "accepted_at", "case_number"])
    return suit


def add_hearing(suit: Lawsuit, *, starts_at: datetime, instance: str = CourtHearing.Instance.FIRST, kind: str = "",
                room: str = "", judge: str = "", user=None) -> CourtHearing:
    if suit.status == Lawsuit.Status.CLOSED:
        raise ClaimError("Дело завершено")
    if instance != CourtHearing.Instance.FIRST and suit.status in (Lawsuit.Status.DECIDED, Lawsuit.Status.ENFORCEMENT):
        suit.status = Lawsuit.Status.APPEAL
        suit.save(update_fields=["status"])
    return CourtHearing.objects.create(lawsuit=suit, starts_at=starts_at, instance=instance, kind=kind, room=room,
                                       judge=judge, author=user)


def hearing_result(hearing: CourtHearing, *, result: str, next_at: datetime | None = None, user=None) -> CourtHearing | None:
    hearing.result = result.strip()
    hearing.save(update_fields=["result"])
    if next_at:
        return add_hearing(hearing.lawsuit, starts_at=next_at, instance=hearing.instance, kind="Отложенное заседание",
                           room=hearing.room, judge=hearing.judge, user=user)
    return None


@transaction.atomic
def record_decision(suit: Lawsuit, *, decided_at: date, result: str, awarded_debt: Decimal, awarded_penalty: Decimal,
                    awarded_costs: Decimal = ZERO, duty_to_budget: Decimal = ZERO, effective_at: date | None = None,
                    instance: str = CourtHearing.Instance.FIRST, penalty_until_paid: bool = True, note: str = "",
                    user=None) -> CourtDecision:
    if awarded_debt > suit.debt or awarded_penalty > suit.penalty + suit.other:
        raise ClaimError("Присуждено больше заявленного — проверьте суммы")
    decision = CourtDecision.objects.create(
        lawsuit=suit, instance=instance, decided_at=decided_at, effective_at=effective_at, result=result,
        awarded_debt=awarded_debt, awarded_penalty=awarded_penalty, awarded_costs=awarded_costs,
        duty_to_budget=duty_to_budget, penalty_until_paid=penalty_until_paid, note=note, author=user,
    )
    suit.status, suit.result = Lawsuit.Status.DECIDED, result
    if result in (Lawsuit.Result.LOST, Lawsuit.Result.WITHDRAWN) and effective_at:
        suit.status, suit.closed_at = Lawsuit.Status.CLOSED, effective_at
    suit.save(update_fields=["status", "result", "closed_at"])
    return decision


def _accrue_penalties(contract: LeaseContract, day: date, user=None) -> list[PropertyAccrual]:
    """Начисленные пени приводятся к расчёту на дату — иначе разноска оплат не увидит пени, учтённые в решении."""
    from delayu.services.property_penalty import accrue_penalty

    created = []
    for ob in contract.obligations.filter(penalty_rule__isnull=False).exclude(kind=FinancialObligation.Kind.COURT):
        accrual = accrue_penalty(ob, day, user, allow_backdate=True)
        if accrual is not None:
            created.append(accrual)
    return created


def _court_obligation(contract: LeaseContract, day: date) -> FinancialObligation:
    ob = contract.obligations.filter(kind=FinancialObligation.Kind.COURT).first()
    if ob is None:
        base = contract.obligations.exclude(kind=FinancialObligation.Kind.COURT).order_by("pk").first()
        ob = FinancialObligation.objects.create(contract=contract, kind=FinancialObligation.Kind.COURT, date_from=day,
                                                oktmo=base.oktmo if base else "", due_day=1)
    return ob


@transaction.atomic
def apply_decision(decision: CourtDecision, user=None) -> list[PropertyAccrual]:
    """Отражение решения в расчётах после вступления в силу.

    Отказ во взыскании части долга — списание (корректировка) самых ранних неоплаченных начислений;
    пени — выравнивание до присуждённой суммы на дату расчёта иска; судебные расходы — начисление
    по отдельному обязательству «Судебные расходы» (пени на них не начисляются).
    """
    from delayu.services.property_accrual import _create_accrual

    if decision.applied_at:
        raise ClaimError("Решение уже отражено в расчётах")
    if not decision.effective_at:
        raise ClaimError("Укажите дату вступления решения в силу")
    suit = decision.lawsuit
    contract = suit.contract
    day = decision.effective_at
    reason = (f"Решение {decision.get_instance_display().lower()} от {decision.decided_at:%d.%m.%Y}"
              f"{', дело № ' + suit.case_number if suit.case_number else ''}")
    created: list[PropertyAccrual] = []
    writeoff = suit.debt - decision.awarded_debt
    if writeoff > 0:
        rest = writeoff
        for ob in contract.obligations.exclude(kind=FinancialObligation.Kind.COURT).order_by("pk"):
            for row in unpaid_on(ob, suit.on_date):
                if rest <= 0:
                    break
                accrual = ob.accruals.filter(due_date=row["due"], kind__in=[
                    PropertyAccrual.Kind.PRINCIPAL, PropertyAccrual.Kind.INTEREST, PropertyAccrual.Kind.OPENING,
                ]).order_by("pk").first()
                if accrual is None:
                    continue
                take = min(rest, row["rest"])
                created.append(_create_accrual(
                    ob, kind=PropertyAccrual.Kind.ADJUSTMENT, start=accrual.period_from, end=accrual.period_to,
                    due=max(accrual.due_date, day), amount=-take, calc=None, user=user, adjusts=accrual,
                    reason=f"Списание: во взыскании отказано. {reason}",
                ))
                rest -= take
        if rest > 0:
            raise ClaimError(f"Не удалось распределить списание долга: остаток {money(rest)}")
    if decision.result != Lawsuit.Result.LOST or decision.awarded_penalty:
        current = penalty_on(contract, suit.on_date)["net"]
        diff = decision.awarded_penalty - current
        if diff:
            ob = contract.obligations.exclude(kind=FinancialObligation.Kind.COURT).order_by("pk").first()
            created.append(_create_accrual(
                ob, kind=PropertyAccrual.Kind.PENALTY_COURT, start=suit.on_date, end=suit.on_date, due=suit.on_date,
                amount=diff, calc=None, user=user,
                reason=f"Пени по решению суда: присуждено {money(decision.awarded_penalty)} на {suit.on_date:%d.%m.%Y}. {reason}",
            ))
    if decision.awarded_costs > 0:
        ob = _court_obligation(contract, day)
        created.append(_create_accrual(
            ob, kind=PropertyAccrual.Kind.COURT_COSTS, start=decision.decided_at, end=decision.decided_at, due=day,
            amount=decision.awarded_costs, calc=None, user=user, reason=f"Судебные расходы. {reason}",
        ))
    if not decision.penalty_until_paid:
        for ob in contract.obligations.exclude(kind=FinancialObligation.Kind.COURT):
            pauses = list(ob.penalty_pauses or [])
            pauses.append({"from": (suit.on_date + timedelta(days=1)).isoformat(), "to": None,
                           "reason": f"Пени после {suit.on_date:%d.%m.%Y} не присуждены. {reason}"})
            ob.penalty_pauses = pauses
            ob.save(update_fields=["penalty_pauses"])
    created += _accrue_penalties(contract, day, user)
    decision.applied_at, decision.applied_by = timezone.now(), user
    decision.applied = [a.pk for a in created]
    decision.save(update_fields=["applied_at", "applied_by", "applied"])
    return created


def close_lawsuit(suit: Lawsuit, *, closed_at: date, result: str = "") -> Lawsuit:
    if suit.enforcements.filter(status__in=Enforcement.ACTIVE).exists():
        raise ClaimError("Есть незавершённое исполнительное производство")
    suit.status, suit.closed_at = Lawsuit.Status.CLOSED, closed_at
    if result:
        suit.result = result
    suit.save(update_fields=["status", "closed_at", "result"])
    return suit


# --- исполнительное производство ------------------------------------------------------------

def add_enforcement(suit: Lawsuit, *, writ_number: str, writ_date: date, amount: Decimal, user=None) -> Enforcement:
    if not suit.decisions.exists():
        raise ClaimError("Сначала внесите решение суда")
    enf = Enforcement.objects.create(lawsuit=suit, writ_number=writ_number.strip(), writ_date=writ_date, amount=amount,
                                     author=user)
    EnforcementEvent.objects.create(enforcement=enf, date=writ_date, text=f"Получен исполнительный лист {enf.writ_number}",
                                    author=user)
    if suit.status in (Lawsuit.Status.DECIDED, Lawsuit.Status.APPEAL):
        suit.status = Lawsuit.Status.ENFORCEMENT
        suit.save(update_fields=["status"])
    return enf


ENFORCEMENT_FLOW = {
    Enforcement.Status.SENT: (("received",), "sent_at", "Лист направлен в ФССП"),
    Enforcement.Status.STARTED: (("received", "sent"), "ip_started_at", "Возбуждено исполнительное производство"),
    Enforcement.Status.FINISHED: (("sent", "started"), "finished_at", "ИП окончено фактическим исполнением"),
    Enforcement.Status.IMPOSSIBLE: (("sent", "started"), "finished_at", "ИП окончено: невозможно взыскать"),
    Enforcement.Status.RETURNED: (("sent", "started"), "finished_at", "Лист возвращён взыскателю"),
    Enforcement.Status.RECALLED: (("received", "sent", "started"), "finished_at", "Лист отозван"),
}


@transaction.atomic
def enforcement_step(enf: Enforcement, status: str, *, day: date, text: str = "", fssp_department: str = "",
                     ip_number: str = "", user=None) -> Enforcement:
    if status not in ENFORCEMENT_FLOW:
        raise ClaimError("Неизвестный этап")
    allowed, field, default_text = ENFORCEMENT_FLOW[status]
    if enf.status not in allowed:
        raise ClaimError(f"Из статуса «{enf.get_status_display()}» нельзя перейти в «{Enforcement.Status(status).label}»")
    if status == Enforcement.Status.STARTED and not (ip_number or enf.ip_number):
        raise ClaimError("Укажите номер исполнительного производства")
    enf.status = status
    setattr(enf, field, day)
    if fssp_department:
        enf.fssp_department = fssp_department.strip()
    if ip_number:
        enf.ip_number = ip_number.strip()
    enf.save()
    EnforcementEvent.objects.create(enforcement=enf, date=day, text=(text or default_text)[:512], author=user)
    return enf


def enforcement_collected(enf: Enforcement) -> Decimal:
    start = enf.ip_started_at or enf.sent_at or enf.writ_date
    return PaymentAllocation.objects.filter(contract=enf.lawsuit.contract, cancelled_at__isnull=True,
                                            payment__date__gte=start).aggregate(s=Sum("amount"))["s"] or ZERO


# --- реструктуризация и мировое соглашение --------------------------------------------------

def split_schedule(amount: Decimal, first_due: date, months: int) -> list[tuple[date, Decimal]]:
    from delayu.services.property_accrual import add_months

    if months < 1:
        raise ClaimError("Число платежей — не меньше одного")
    part = (amount / months).quantize(CENT, rounding=ROUND_HALF_UP)
    rows = [(add_months(first_due, i), part) for i in range(months)]
    rows[-1] = (rows[-1][0], amount - part * (months - 1))
    return rows


@transaction.atomic
def create_restructuring(contract: LeaseContract, *, kind: str, number: str, signed_at: date,
                         items: list[tuple[date, Decimal]], penalty_waived: Decimal = ZERO, pause_penalty: bool = True,
                         grace_days: int = 5, lawsuit: Lawsuit | None = None, note: str = "", user=None) -> Restructuring:
    from delayu.services.property_accrual import _create_accrual

    if not items:
        raise ClaimError("Задайте график платежей")
    if contract.restructurings.filter(status=Restructuring.Status.ACTIVE).exists():
        raise ClaimError("По договору уже исполняется соглашение")
    total = sum((a for _, a in items), ZERO)
    info = debt_on(contract, signed_at)
    if penalty_waived < 0 or penalty_waived > max(info["penalty"], ZERO):
        raise ClaimError(f"Отказ от пени — от 0 до {money(max(info['penalty'], ZERO))}")
    if total > info["debt"] + info["penalty"] - penalty_waived + CENT:
        raise ClaimError(f"Сумма графика {money(total)} больше задолженности {money(info['debt'] + info['penalty'] - penalty_waived)}")
    r = Restructuring.objects.create(
        subsystem=contract.subsystem, contract=contract, lawsuit=lawsuit, kind=kind, number=number.strip(),
        signed_at=signed_at, amount=total, penalty_waived=penalty_waived, pause_penalty=pause_penalty,
        grace_days=grace_days, note=note, author=user,
    )
    RestructuringItem.objects.bulk_create([RestructuringItem(restructuring=r, due_date=d, amount=a) for d, a in items])
    applied = {"penalty": [a.pk for a in _accrue_penalties(contract, signed_at, user)]}
    if penalty_waived > 0:
        ob = contract.obligations.exclude(kind=FinancialObligation.Kind.COURT).order_by("pk").first()
        applied["waiver"] = _create_accrual(
            ob, kind=PropertyAccrual.Kind.PENALTY_COURT, start=signed_at, end=signed_at, due=signed_at,
            amount=-penalty_waived, calc=None, user=user, reason=f"Отказ от взыскания пени: {r}",
        ).pk
    if pause_penalty:
        for ob in contract.obligations.exclude(kind=FinancialObligation.Kind.COURT):
            ob.penalty_pauses = [*(ob.penalty_pauses or []),
                                 {"from": (signed_at + timedelta(days=1)).isoformat(), "to": None, "reason": str(r),
                                  "restructuring": r.pk}]
            ob.save(update_fields=["penalty_pauses"])
        applied["pause"] = True
    r.applied = applied
    r.save(update_fields=["applied"])
    if lawsuit is not None and kind == Restructuring.Kind.SETTLEMENT:
        lawsuit.result = Lawsuit.Result.SETTLED
        lawsuit.save(update_fields=["result"])
    return r


def _end_pause(r: Restructuring, day: date) -> None:
    for ob in r.contract.obligations.exclude(kind=FinancialObligation.Kind.COURT):
        pauses = list(ob.penalty_pauses or [])
        changed = False
        for p in pauses:
            if p.get("restructuring") == r.pk and not p.get("to"):
                p["to"] = day.isoformat()
                changed = True
        if changed:
            ob.penalty_pauses = pauses
            ob.save(update_fields=["penalty_pauses"])


def restructuring_progress(r: Restructuring, today: date | None = None) -> list[dict]:
    """План / факт: оплаты после даты соглашения закрывают платежи графика по порядку."""
    today = today or timezone.localdate()
    paid = paid_since(r.contract, r.signed_at)
    rows, rest = [], paid
    for item in r.items.all():
        covered = min(rest, item.amount)
        rest -= covered
        late = covered < item.amount and today > item.due_date + timedelta(days=r.grace_days)
        rows.append({"item": item, "paid": covered, "left": item.amount - covered, "late": late})
    return rows


@transaction.atomic
def check_restructuring(r: Restructuring, today: date | None = None) -> Restructuring:
    today = today or timezone.localdate()
    if r.status != Restructuring.Status.ACTIVE:
        return r
    rows = restructuring_progress(r, today)
    if all(row["left"] <= 0 for row in rows):
        r.status, r.completed_at = Restructuring.Status.COMPLETED, today
        _end_pause(r, today)
    else:
        late = next((row for row in rows if row["late"]), None)
        if late:
            violated = late["item"].due_date + timedelta(days=r.grace_days + 1)
            r.status, r.violated_at = Restructuring.Status.VIOLATED, violated
            _end_pause(r, late["item"].due_date + timedelta(days=1))
    r.save(update_fields=["status", "completed_at", "violated_at"])
    return r


def cancel_restructuring(r: Restructuring, *, day: date) -> Restructuring:
    if r.status != Restructuring.Status.ACTIVE:
        raise ClaimError("Соглашение не исполняется")
    r.status = Restructuring.Status.CANCELLED
    r.save(update_fields=["status"])
    _end_pause(r, day)
    return r


# --- сводный отчёт и нагрузка юристов -------------------------------------------------------

def summary(subsystem, start: date, end: date) -> dict:
    claims = Claim.objects.filter(subsystem=subsystem, date__range=(start, end))
    by_status = {s: {"label": label, "count": 0, "sum": ZERO} for s, label in Claim.Status.choices}
    for row in claims.values("status").annotate(n=Count("pk"), d=Sum("debt"), p=Sum("penalty")):
        by_status[row["status"]].update(count=row["n"], sum=(row["d"] or ZERO) + (row["p"] or ZERO))
    claims_paid = sum((c.paid_after for c in claims), ZERO)
    suits = Lawsuit.objects.filter(subsystem=subsystem, created_at__date__range=(start, end))
    decisions = CourtDecision.objects.filter(lawsuit__subsystem=subsystem, decided_at__range=(start, end))
    dec = decisions.aggregate(debt=Sum("awarded_debt"), penalty=Sum("awarded_penalty"), costs=Sum("awarded_costs"),
                              duty=Sum("duty_to_budget"))
    results = {r: {"label": label, "count": 0} for r, label in Lawsuit.Result.choices}
    for row in decisions.values("result").annotate(n=Count("pk")):
        results[row["result"]]["count"] = row["n"]
    enf = Enforcement.objects.filter(lawsuit__subsystem=subsystem)
    collected = sum((enforcement_collected(e) for e in enf.filter(status__in=Enforcement.ACTIVE)), ZERO)
    restr = Restructuring.objects.filter(subsystem=subsystem)
    dec = {k: v or ZERO for k, v in dec.items()}
    dec["awarded"] = dec["debt"] + dec["penalty"]
    return {
        "start": start, "end": end,
        "claims": {"count": claims.count(), "sum": sum((s["sum"] for s in by_status.values()), ZERO),
                   "paid_after": claims_paid, "by_status": [s for s in by_status.values() if s["count"]]},
        "lawsuits": {"count": suits.count(), "price": suits.aggregate(s=Sum("price"))["s"] or ZERO,
                     "duty": suits.aggregate(s=Sum("state_duty"))["s"] or ZERO,
                     "active": Lawsuit.objects.filter(subsystem=subsystem, status__in=Lawsuit.ACTIVE).count()},
        "decisions": {"count": decisions.count(), **dec,
                      "results": [r for r in results.values() if r["count"]]},
        "enforcement": {"active": enf.filter(status__in=Enforcement.ACTIVE).count(),
                        "amount": enf.filter(status__in=Enforcement.ACTIVE).aggregate(s=Sum("amount"))["s"] or ZERO,
                        "collected": collected},
        "restructurings": {"active": restr.filter(status=Restructuring.Status.ACTIVE).count(),
                           "violated": restr.filter(status=Restructuring.Status.VIOLATED).count(),
                           "amount": restr.filter(status=Restructuring.Status.ACTIVE).aggregate(s=Sum("amount"))["s"] or ZERO},
    }


def lawyer_load(subsystem, today: date | None = None) -> list[dict]:
    today = today or timezone.localdate()
    horizon = today + timedelta(days=30)
    rows = {}
    suits = Lawsuit.objects.filter(subsystem=subsystem, status__in=Lawsuit.ACTIVE).select_related("lawyer")
    for s in suits:
        key = s.lawyer_id or 0
        row = rows.setdefault(key, {"lawyer": s.lawyer, "active": 0, "price": ZERO, "hearings": 0, "no_result": 0,
                                    "preparing": 0})
        row["active"] += 1
        row["price"] += s.price
        row["preparing"] += int(s.status == Lawsuit.Status.PREPARING)
    hearings = CourtHearing.objects.filter(lawsuit__subsystem=subsystem, lawsuit__status__in=Lawsuit.ACTIVE)
    for h in hearings.filter(starts_at__date__range=(today, horizon)).values("lawsuit__lawyer"):
        rows.setdefault(h["lawsuit__lawyer"] or 0, {"lawyer": None, "active": 0, "price": ZERO, "hearings": 0,
                                                    "no_result": 0, "preparing": 0})["hearings"] += 1
    for h in hearings.filter(starts_at__date__lt=today, result="").values("lawsuit__lawyer"):
        rows.setdefault(h["lawsuit__lawyer"] or 0, {"lawyer": None, "active": 0, "price": ZERO, "hearings": 0,
                                                    "no_result": 0, "preparing": 0})["no_result"] += 1
    return sorted(rows.values(), key=lambda r: -r["active"])


def summary_xlsx(data: dict, load: list[dict]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Сводка"
    ws.append([f"Претензионно-исковая работа за период {data['start']:%d.%m.%Y} — {data['end']:%d.%m.%Y}"])
    ws.append(["Претензий направлено (сформировано)", data["claims"]["count"], float(data["claims"]["sum"])])
    for s in data["claims"]["by_status"]:
        ws.append([f"  {s['label']}", s["count"], float(s["sum"])])
    ws.append(["Оплачено после претензий", "", float(data["claims"]["paid_after"])])
    ws.append(["Исков подготовлено", data["lawsuits"]["count"], float(data["lawsuits"]["price"])])
    ws.append(["Госпошлина по искам", "", float(data["lawsuits"]["duty"])])
    ws.append(["Решений", data["decisions"]["count"], ""])
    for r in data["decisions"]["results"]:
        ws.append([f"  {r['label']}", r["count"], ""])
    ws.append(["Присуждено основного долга", "", float(data["decisions"]["debt"])])
    ws.append(["Присуждено пени", "", float(data["decisions"]["penalty"])])
    ws.append(["Судебные расходы", "", float(data["decisions"]["costs"])])
    ws.append(["Исполнительных производств в работе", data["enforcement"]["active"], float(data["enforcement"]["amount"])])
    ws.append(["Поступило в ходе исполнения", "", float(data["enforcement"]["collected"])])
    ws.append(["Соглашений исполняется", data["restructurings"]["active"], float(data["restructurings"]["amount"])])
    ws2 = wb.create_sheet("Юристы")
    ws2.append(["Юрист", "Дел в работе", "На подготовке", "Цена исков", "Заседаний за 30 дней", "Заседаний без результата"])
    for r in load:
        ws2.append([str(r["lawyer"] or "Не назначен"), r["active"], r["preparing"], float(r["price"]), r["hearings"],
                    r["no_result"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

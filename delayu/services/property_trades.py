"""P14. Приватизация и торги.

Прогнозный план приватизации (ст. 10 178-ФЗ), торги на продажу и право аренды (178-ФЗ, ст. 17.1 135-ФЗ,
ст. 39.11–39.13 ЗК РФ), заявки и задатки, итоги, договор с победителем, преимущественное право (159-ФЗ).
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from delayu.models_property import (
    PropertyBasisDocument,
    PropertyDisposal,
    PropertyLegalState,
    PropertyObject,
    PropertySubject,
)
from delayu.models_property_contracts import LeaseContract
from delayu.models_property_trades import (
    Auction,
    AuctionApplication,
    AuctionLot,
    PrivatizationItem,
    PrivatizationPlan,
)
from delayu.services import property_casework as cw
from delayu.services import property_contracts as pc
from delayu.services.property_objects import exclude_object

P, I, A, L, App = PrivatizationPlan, PrivatizationItem, Auction, AuctionLot, AuctionApplication
SALE_PURPOSES = {A.Purpose.SALE, A.Purpose.LAND_SALE}
# Минимальный срок от размещения извещения до проведения торгов, дней.
NOTICE_DAYS = {A.Purpose.SALE: 30, A.Purpose.LAND_SALE: 30, A.Purpose.LAND_LEASE: 30, A.Purpose.LEASE: 20, A.Purpose.NTO: 20}
CONTRACT_KIND = {A.Purpose.LEASE: LeaseContract.Kind.LEASE_TREASURY, A.Purpose.LAND_LEASE: LeaseContract.Kind.LEASE_LAND_MO,
                 A.Purpose.NTO: LeaseContract.Kind.NTO}
DEPOSIT_RETURN_DAYS = 5
OFFER_DAYS = 30
PREEMPTIVE_MIN_YEARS = 5


class TradeError(cw.CaseError):
    pass


# --- Прогнозный план -----------------------------------------------------------------------------

def create_plan(subsystem, *, user=None, **fields) -> P:
    if fields["year_to"] < fields["year_from"]:
        raise TradeError("Окончание периода раньше начала")
    if fields["year_to"] - fields["year_from"] > 2:
        raise TradeError("Плановый период — не более трёх лет")
    plan = P.objects.create(subsystem=subsystem, created_by=user, **fields)
    cw.log(plan, "План зарегистрирован", user=user)
    return plan


def add_plan_item(plan: P, *, obj: PropertyObject, **fields) -> I:
    if obj.subsystem_id != plan.subsystem_id:
        raise TradeError("Объект другой подсистемы")
    if obj.status == PropertyObject.Status.EXCLUDED:
        raise TradeError(f"Объект {obj.reg_number} исключён из реестра")
    if plan.items.filter(object=obj).exists():
        raise TradeError(f"Объект {obj.reg_number} уже включён в план")
    busy = I.objects.filter(object=obj, plan__subsystem=plan.subsystem).exclude(plan=plan).exclude(
        status__in=(I.Status.NOT_SOLD, I.Status.EXCLUDED)
    ).first()
    if busy:
        raise TradeError(f"Объект {obj.reg_number} уже в плане «{busy.plan}»")
    year = fields.get("year")
    if year and not plan.year_from <= year <= plan.year_to:
        raise TradeError("Год продажи вне планового периода")
    if fields.get("quarter") and not 1 <= fields["quarter"] <= 4:
        raise TradeError("Квартал — от 1 до 4")
    if fields.get("method") == I.Method.PREEMPTIVE and not fields.get("buyer"):
        raise TradeError("Для преимущественного права укажите арендатора")
    item = I.objects.create(plan=plan, object=obj, **fields)
    if plan.status == P.Status.APPROVED:
        _mark_planned(item, plan.approval_date, plan.basis)
    return item


def _mark_planned(item: I, day: date, basis) -> None:
    obj = item.object
    if not obj.legal_states.filter(kind=PropertyLegalState.Kind.PRIVATIZATION_PLAN, date_to__isnull=True).exists():
        PropertyLegalState.objects.create(object=obj, kind=PropertyLegalState.Kind.PRIVATIZATION_PLAN,
                                          date_from=max(day, obj.included_at), basis=basis, note=str(item.plan))


def _unmark_planned(item: I, day: date, basis=None) -> None:
    item.object.legal_states.filter(
        kind=PropertyLegalState.Kind.PRIVATIZATION_PLAN, date_to__isnull=True, date_from__lt=day
    ).update(date_to=day, termination_basis=basis)


@transaction.atomic
def approve_plan(plan: P, *, number: str, day: date, user=None) -> P:
    if plan.status != P.Status.DRAFT:
        raise TradeError("План уже утверждён")
    if not plan.items.exists():
        raise TradeError("В плане нет объектов")
    if not number:
        raise TradeError("Укажите номер решения об утверждении")
    plan.basis = PropertyBasisDocument.objects.create(
        subsystem=plan.subsystem, kind=PropertyBasisDocument.Kind.DECISION, number=number, date=day,
        issuer="Городская Дума Краснодара", title=f"Об утверждении прогнозного плана (программы) приватизации {plan}",
    )
    plan.status, plan.approval_number, plan.approval_date = P.Status.APPROVED, number, day
    plan.save(update_fields=["basis", "status", "approval_number", "approval_date"])
    for item in plan.items.select_related("object"):
        _mark_planned(item, day, plan.basis)
    cw.log(plan, f"План утверждён решением № {number}", user=user, day=day)
    return plan


@transaction.atomic
def exclude_item(item: I, *, day: date, reason: str, user=None) -> I:
    if item.status in (I.Status.SOLD, I.Status.EXCLUDED):
        raise TradeError("Объект уже приватизирован или исключён")
    if not reason:
        raise TradeError("Укажите основание исключения")
    item.status, item.notes = I.Status.EXCLUDED, reason[:512]
    item.save(update_fields=["status", "notes"])
    _unmark_planned(item, day)
    cw.log(item.plan, f"Исключён объект {item.object.reg_number}", user=user, day=day, note=reason)
    return item


@transaction.atomic
def sell_item(item: I, *, price: Decimal, day: date, user=None, basis=None, kind=PropertyDisposal.Kind.PRIVATIZATION) -> I:
    if item.status == I.Status.SOLD:
        raise TradeError("Объект уже приватизирован")
    if price <= 0:
        raise TradeError("Укажите цену продажи")
    item.status, item.sale_price, item.sale_date = I.Status.SOLD, price, day
    item.save(update_fields=["status", "sale_price", "sale_date"])
    exclude_object(item.object, kind=kind, day=day, basis=basis, author=user, note=f"{item.get_method_display()}: {price} руб.")
    cw.log(item.plan, f"Приватизирован {item.object.reg_number}: {price:,.2f} руб.".replace(",", " "), user=user, day=day)
    return item


# --- Преимущественное право арендатора (159-ФЗ) ----------------------------------------------------

@transaction.atomic
def send_offer(item: I, *, day: date, price: Decimal, installment_years: int | None = None, user=None) -> I:
    if item.method != I.Method.PREEMPTIVE:
        raise TradeError("Предложение направляется только при реализации преимущественного права")
    if item.status not in (I.Status.PLANNED, I.Status.IN_PROGRESS):
        raise TradeError("Предложение уже направлено или объект выбыл")
    if item.plan.status != P.Status.APPROVED:
        raise TradeError("План ещё не утверждён")
    if price <= 0:
        raise TradeError("Укажите цену по отчёту об оценке")
    if installment_years is not None and not PREEMPTIVE_MIN_YEARS <= installment_years <= 7:
        raise TradeError("Рассрочка по 159-ФЗ — от 5 до 7 лет")
    item.appraisal_price, item.installment_years = price, installment_years
    item.offer_sent_at, item.offer_deadline, item.status = day, day + timedelta(days=OFFER_DAYS), I.Status.OFFER_SENT
    item.save(update_fields=["appraisal_price", "installment_years", "offer_sent_at", "offer_deadline", "status"])
    cw.log(item.plan, f"Предложение о выкупе {item.object.reg_number} направлено {item.buyer}", user=user, day=day,
           note=f"Срок принятия до {item.offer_deadline:%d.%m.%Y}")
    return item


def accept_offer(item: I, *, day: date, user=None) -> I:
    if item.status != I.Status.OFFER_SENT:
        raise TradeError("Предложение не направлялось")
    if day > item.offer_deadline:
        raise TradeError(f"Срок принятия истёк {item.offer_deadline:%d.%m.%Y}: преимущественное право утрачено")
    return sell_item(item, price=item.appraisal_price, day=day, user=user)


@transaction.atomic
def offer_lapsed(item: I, *, day: date, user=None) -> I:
    if item.status != I.Status.OFFER_SENT:
        raise TradeError("Предложение не направлялось")
    if day <= item.offer_deadline:
        raise TradeError("Срок принятия предложения ещё не истёк")
    item.status, item.method = I.Status.PLANNED, I.Method.AUCTION
    item.save(update_fields=["status", "method"])
    cw.log(item.plan, f"Арендатор не принял предложение по {item.object.reg_number}: продажа на торгах", user=user, day=day)
    return item


def plan_report(plan: P) -> dict:
    items = list(plan.items.select_related("object", "buyer"))
    sold = [i for i in items if i.status == I.Status.SOLD]
    return {
        "plan": {"title": str(plan), "approval": f"№ {plan.approval_number} от {plan.approval_date:%d.%m.%Y}"
                 if plan.approval_date else "не утверждён"},
        "rows": [
            {"n": n, "reg_number": i.object.reg_number, "name": i.object.name, "address": i.object.address,
             "method": i.get_method_display(), "term": f"{i.quarter or '—'} кв. {i.year or ''}".strip(),
             "expected": i.expected_price or "", "status": i.get_status_display(), "price": i.sale_price or "",
             "date": i.sale_date}
            for n, i in enumerate(items, start=1)
        ],
        "total": len(items), "sold": len(sold),
        "income": sum((i.sale_price for i in sold), Decimal(0)),
        "expected": sum((i.expected_price or Decimal(0) for i in items), Decimal(0)),
        "today": timezone.localdate(),
    }


def plan_report_xlsx(plan: P) -> bytes:
    from openpyxl import Workbook

    data = plan_report(plan)
    wb = Workbook()
    ws = wb.active
    ws.title = "Итоги приватизации"
    ws.append([data["plan"]["title"], data["plan"]["approval"]])
    ws.append(["№", "Реестровый номер", "Наименование", "Адрес", "Способ", "Срок", "Ориентировочная цена", "Статус",
               "Цена продажи", "Дата продажи"])
    for r in data["rows"]:
        ws.append([r["n"], r["reg_number"], r["name"], r["address"], r["method"], r["term"], r["expected"], r["status"],
                   r["price"], r["date"]])
    ws.append([])
    ws.append(["Итого объектов", data["total"], "Приватизировано", data["sold"], "Поступления, руб.", data["income"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- Торги -----------------------------------------------------------------------------------------

def create_auction(subsystem, *, user=None, **fields) -> A:
    today = timezone.localdate()
    if fields.get("form") == A.Form.NO_PRICE and fields.get("purpose") not in SALE_PURPOSES:
        raise TradeError("Продажа без объявления цены — только для приватизации")
    if fields.get("form") == A.Form.PUBLIC_OFFER and fields.get("purpose") != A.Purpose.SALE:
        raise TradeError("Публичное предложение — только для приватизации")
    auction = A.objects.create(subsystem=subsystem, number=cw.next_number(subsystem, "auction", "Т", today.year),
                               created_by=user, **fields)
    cw.log(auction, "Торги зарегистрированы", user=user)
    return auction


def add_lot(auction: A, *, obj: PropertyObject, start_price: Decimal, plan_item: I | None = None, **fields) -> L:
    if auction.status != A.Status.DRAFT:
        raise TradeError("Лоты добавляются при подготовке торгов")
    if obj.subsystem_id != auction.subsystem_id or obj.status == PropertyObject.Status.EXCLUDED:
        raise TradeError("Объект не найден в реестре или исключён")
    land = obj.kind == PropertyObject.Kind.LAND
    if auction.purpose in (A.Purpose.LAND_SALE, A.Purpose.LAND_LEASE) and not land:
        raise TradeError("Для торгов по земле нужен земельный участок")
    if auction.purpose in (A.Purpose.SALE, A.Purpose.LEASE) and land:
        raise TradeError("Земельный участок выставляется на торги по земле")
    if auction.form == A.Form.NO_PRICE:
        start_price = start_price or Decimal(0)
    elif start_price is None or start_price <= 0:
        raise TradeError("Укажите начальную цену")
    active = L.objects.filter(object=obj, status__in=(L.Status.OPEN, L.Status.SOLD)).exclude(auction=auction).exclude(
        auction__status__in=(A.Status.CANCELLED, A.Status.FAILED)
    )
    if active.exists():
        raise TradeError(f"Объект {obj.reg_number} уже выставлен на других торгах")
    if auction.purpose == A.Purpose.SALE and plan_item is None:
        plan_item = I.objects.filter(object=obj, plan__subsystem=auction.subsystem, plan__status=P.Status.APPROVED,
                                     status__in=(I.Status.PLANNED, I.Status.NOT_SOLD)).first()
        if plan_item is None:
            raise TradeError(f"Объект {obj.reg_number} не включён в утверждённый план приватизации")
    if auction.purpose in (A.Purpose.LEASE, A.Purpose.LAND_LEASE, A.Purpose.NTO) and not fields.get("lease_years"):
        raise TradeError("Укажите срок договора, лет")
    number = (auction.lots.order_by("-number").values_list("number", flat=True).first() or 0) + 1
    lot = L.objects.create(auction=auction, number=number, object=obj, plan_item=plan_item, start_price=start_price, **fields)
    if plan_item:
        I.objects.filter(pk=plan_item.pk).update(status=I.Status.IN_PROGRESS)
    return lot


def gis_torgi_number(auction: A) -> str:
    return f"2100000{auction.subsystem_id:03d}{auction.pk:07d}"


@transaction.atomic
def publish(auction: A, *, publish_date: date, applications_from: date, applications_to: date, auction_date: date,
            user=None) -> A:
    if auction.status != A.Status.DRAFT:
        raise TradeError("Извещение уже размещено")
    if not auction.lots.exists():
        raise TradeError("Нет ни одного лота")
    if not publish_date <= applications_from <= applications_to < auction_date:
        raise TradeError("Порядок дат: размещение ≤ начало приёма ≤ окончание приёма < дата торгов")
    min_days = NOTICE_DAYS[auction.purpose]
    if (auction_date - publish_date).days < min_days:
        raise TradeError(f"От размещения извещения до торгов — не менее {min_days} дней")
    auction.publish_date, auction.applications_from = publish_date, applications_from
    auction.applications_to, auction.auction_date = applications_to, auction_date
    auction.status = A.Status.PUBLISHED
    auction.notice_number = auction.notice_number or gis_torgi_number(auction)
    auction.save()
    cw.log(auction, f"Извещение размещено на ГИС Торги № {auction.notice_number}", user=user, day=publish_date,
           note="Эмулятор ГИС Торги: извещение принято" if not auction.electronic else f"Площадка: {auction.platform}")
    return auction


def notice_xml(auction: A) -> bytes:
    """Извещение в формате обмена ГИС Торги (структура упрощена до обязательных реквизитов)."""
    lots = "".join(
        f"<lot><lotNumber>{lot.number}</lotNumber><description>{escape(lot.object.name)}</description>"
        f"<location>{escape(lot.object.address)}</location><cadastralNumber>{escape(lot.object.cadastral_number)}"
        f"</cadastralNumber><startPrice>{lot.start_price}</startPrice><priceStep>{lot.step_percent}</priceStep>"
        f"<deposit>{lot.deposit_amount}</deposit>{f'<contractYears>{lot.lease_years}</contractYears>' if lot.lease_years else ''}"
        "</lot>"
        for lot in auction.lots.select_related("object")
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<notification xmlns="urn://torgi.gov.ru/notification/1.0"><noticeNumber>{auction.notice_number}</noticeNumber>'
        f"<biddType>{auction.purpose}</biddType><biddForm>{auction.form}</biddForm>"
        f"<electronic>{str(auction.electronic).lower()}</electronic><etp>{escape(auction.platform)}</etp>"
        f"<title>{escape(auction.title)}</title><publishDate>{auction.publish_date}</publishDate>"
        f"<applicationsStart>{auction.applications_from}</applicationsStart>"
        f"<applicationsEnd>{auction.applications_to}</applicationsEnd><auctionDate>{auction.auction_date}</auctionDate>"
        f"<lots>{lots}</lots></notification>"
    )
    return xml.encode("utf-8")


def register_application(lot: L, *, applicant: PropertySubject, day: date, deposit_paid_at: date | None = None) -> App:
    auction = lot.auction
    if auction.status != A.Status.PUBLISHED or lot.status != L.Status.OPEN:
        raise TradeError("Приём заявок не ведётся")
    if not auction.applications_from <= day <= auction.applications_to:
        raise TradeError(f"Заявки принимаются с {auction.applications_from:%d.%m.%Y} по {auction.applications_to:%d.%m.%Y}")
    if lot.applications.filter(applicant=applicant).exists():
        raise TradeError("Заявитель уже подал заявку на этот лот")
    app = App.objects.create(lot=lot, applicant=applicant, submitted_at=day, deposit_paid_at=deposit_paid_at)
    cw.log(auction, f"Заявка на лот {lot.number}: {applicant}", day=day)
    return app


@transaction.atomic
def review(auction: A, *, day: date, user=None) -> dict:
    """Рассмотрение заявок: допуск при поступившем задатке, иначе отказ; лот без участников — не состоялся."""
    if auction.status != A.Status.PUBLISHED:
        raise TradeError("Рассматриваются заявки торгов в стадии приёма")
    if day <= auction.applications_to:
        raise TradeError("Приём заявок ещё не окончен")
    stats = {"admitted": 0, "rejected": 0, "failed_lots": 0}
    for lot in auction.lots.filter(status=L.Status.OPEN):
        for app in lot.applications.filter(status=App.Status.SUBMITTED):
            paid = app.deposit_paid_at and app.deposit_paid_at <= auction.applications_to
            if paid or auction.form == A.Form.NO_PRICE:
                app.status = App.Status.ADMITTED
                stats["admitted"] += 1
            else:
                app.status, app.reject_reason = App.Status.REJECTED, "Задаток не поступил на дату окончания приёма заявок"
                app.deposit_return_due = day + timedelta(days=DEPOSIT_RETURN_DAYS) if app.deposit_paid_at else None
                stats["rejected"] += 1
            app.save(update_fields=["status", "reject_reason", "deposit_return_due"])
        if not lot.applications.filter(status=App.Status.ADMITTED).exists():
            _fail_lot(lot, day, "Нет допущенных заявок")
            stats["failed_lots"] += 1
    auction.status = A.Status.REVIEW
    auction.save(update_fields=["status"])
    _finish_if_done(auction)
    cw.log(auction, "Заявки рассмотрены", user=user, day=day,
           note=f"Допущено {stats['admitted']}, отказано {stats['rejected']}, лотов не состоялось {stats['failed_lots']}")
    return stats


def _fail_lot(lot: L, day: date, reason: str) -> None:
    lot.status, lot.protocol_date, lot.fail_reason = L.Status.FAILED, day, reason
    lot.save(update_fields=["status", "protocol_date", "fail_reason"])
    for app in lot.applications.exclude(deposit_paid_at=None).filter(deposit_returned_at=None, deposit_return_due=None):
        app.deposit_return_due = day + timedelta(days=DEPOSIT_RETURN_DAYS)
        app.save(update_fields=["deposit_return_due"])
    if lot.plan_item_id:
        I.objects.filter(pk=lot.plan_item_id, status=I.Status.IN_PROGRESS).update(status=I.Status.NOT_SOLD)


def _finish_if_done(auction: A) -> None:
    lots = list(auction.lots.values_list("status", flat=True))
    if lots and L.Status.OPEN not in lots and auction.status in (A.Status.REVIEW, A.Status.PUBLISHED):
        auction.status = A.Status.COMPLETED if any(s in (L.Status.SOLD, L.Status.CONTRACT) for s in lots) else A.Status.FAILED
        auction.save(update_fields=["status"])


@transaction.atomic
def record_result(lot: L, *, winner: App, price: Decimal, day: date, user=None) -> L:
    """Итоги по лоту: победитель и цена; при единственном участнике — договор по начальной цене (кроме приватизации)."""
    auction = lot.auction
    if auction.status != A.Status.REVIEW or lot.status != L.Status.OPEN:
        raise TradeError("Итоги подводятся после рассмотрения заявок по выставленному лоту")
    winner = App.objects.select_for_update().get(pk=winner.pk)
    if winner.lot_id != lot.pk or winner.status != App.Status.ADMITTED:
        raise TradeError("Победителем может быть только допущенный участник этого лота")
    if day < auction.auction_date:
        raise TradeError(f"Торги назначены на {auction.auction_date:%d.%m.%Y}")
    admitted = lot.applications.filter(status=App.Status.ADMITTED)
    single = admitted.count() == 1
    if single and auction.purpose == A.Purpose.SALE:
        raise TradeError("Приватизация при единственном участнике не проводится: признайте лот несостоявшимся")
    if auction.form == A.Form.AUCTION:
        floor = lot.start_price
        if not single and price < floor + round(lot.start_price * lot.step_percent / 100, 2):
            raise TradeError("Цена победителя должна быть не ниже начальной цены плюс шаг аукциона")
        if single and price != lot.start_price:
            raise TradeError("С единственным участником договор заключается по начальной цене")
    elif auction.form == A.Form.PUBLIC_OFFER and price < lot.cutoff_price:
        raise TradeError(f"Цена ниже цены отсечения ({lot.cutoff_price} руб.)")
    elif auction.form == A.Form.CONTEST and price < lot.start_price:
        raise TradeError("Цена ниже начальной")
    elif price <= 0:
        raise TradeError("Укажите цену")
    for app in admitted:
        if app.pk == winner.pk:
            app.status, app.bid = App.Status.WINNER, price
        else:
            app.status, app.deposit_return_due = App.Status.PARTICIPANT, day + timedelta(days=DEPOSIT_RETURN_DAYS)
        app.save(update_fields=["status", "bid", "deposit_return_due"])
    lot.status, lot.final_price, lot.protocol_date = L.Status.SOLD, price, day
    lot.save(update_fields=["status", "final_price", "protocol_date"])
    _finish_if_done(auction)
    cw.log(auction, f"Лот {lot.number}: победитель {winner.applicant}, {price:,.2f} руб.".replace(",", " "), user=user, day=day,
           note="Единственный участник" if single else f"Участников: {admitted.count()}")
    return lot


@transaction.atomic
def fail_lot(lot: L, *, day: date, reason: str, user=None) -> L:
    if lot.status != L.Status.OPEN or lot.auction.status not in (A.Status.PUBLISHED, A.Status.REVIEW):
        raise TradeError("Признать несостоявшимся можно выставленный лот")
    if not reason:
        raise TradeError("Укажите причину")
    _fail_lot(lot, day, reason)
    if lot.auction.status == A.Status.PUBLISHED and not lot.auction.lots.filter(status=L.Status.OPEN).exists():
        lot.auction.status = A.Status.REVIEW
    _finish_if_done(lot.auction)
    cw.log(lot.auction, f"Лот {lot.number} не состоялся", user=user, day=day, note=reason)
    return lot


@transaction.atomic
def cancel_auction(auction: A, *, day: date, reason: str, user=None) -> A:
    if auction.status in (A.Status.COMPLETED, A.Status.FAILED, A.Status.CANCELLED):
        raise TradeError("Торги завершены")
    if not reason:
        raise TradeError("Укажите основание отмены")
    for lot in auction.lots.filter(status=L.Status.OPEN):
        lot.status, lot.fail_reason = L.Status.CANCELLED, reason[:512]
        lot.save(update_fields=["status", "fail_reason"])
        lot.applications.exclude(deposit_paid_at=None).update(deposit_return_due=day + timedelta(days=DEPOSIT_RETURN_DAYS))
        if lot.plan_item_id:
            I.objects.filter(pk=lot.plan_item_id, status=I.Status.IN_PROGRESS).update(status=I.Status.PLANNED)
    auction.status = A.Status.CANCELLED
    auction.save(update_fields=["status"])
    cw.log(auction, "Торги отменены", user=user, day=day, note=reason)
    return auction


def return_deposit(app: App, *, day: date) -> App:
    if not app.deposit_paid_at or app.deposit_returned_at:
        raise TradeError("Задаток не поступал или уже возвращён")
    if app.status == App.Status.WINNER:
        raise TradeError("Задаток победителя засчитывается в оплату")
    app.deposit_returned_at = day
    app.save(update_fields=["deposit_returned_at"])
    return app


def _lessor(obj: PropertyObject):
    if obj.holder_id and not obj.in_treasury:
        return obj.holder
    return PropertySubject.objects.filter(subsystem=obj.subsystem, kind=PropertySubject.Kind.PUBLIC).order_by("pk").first()


@transaction.atomic
def conclude(lot: L, *, day: date, user=None) -> L:
    """Договор с победителем: аренда — проект договора с годовой платой по итогам торгов; продажа — выбытие из реестра."""
    if lot.status != L.Status.SOLD:
        raise TradeError("Договор заключается по лоту с определённым победителем")
    winner = lot.applications.get(status=App.Status.WINNER)
    auction = lot.auction
    if day < lot.protocol_date:
        raise TradeError("Дата договора раньше протокола")
    if auction.purpose in SALE_PURPOSES:
        if lot.plan_item_id:
            sell_item(lot.plan_item, price=lot.final_price, day=day, user=user, basis=None)
        else:
            exclude_object(lot.object, kind=PropertyDisposal.Kind.SALE, day=day, author=user,
                           note=f"Торги {auction.number}, лот {lot.number}")
    else:
        years = lot.lease_years or 1
        contract = pc.create_contract(
            auction.subsystem,
            fields={"number": "", "signed_at": day, "kind": CONTRACT_KIND[auction.purpose], "lessor": _lessor(lot.object),
                    "tenant": winner.applicant, "date_from": day, "date_to": _add_years(day, years) - timedelta(days=1),
                    "purpose": auction.title[:512], "basis": LeaseContract.Basis.AUCTION,
                    "notes": f"По итогам торгов {auction.number}, лот {lot.number}, протокол от {lot.protocol_date:%d.%m.%Y}"},
            items=[{"object": lot.object, "area": lot.area or lot.object.area}],
            obligation={"due_day": 10},
            params={"annual_amount": f"{lot.final_price:.2f}"},
            user=user,
        )
        lot.contract = contract
    lot.status = L.Status.CONTRACT
    lot.save(update_fields=["status", "contract"])
    cw.log(auction, f"Лот {lot.number}: договор с {winner.applicant}" + (f" № {lot.contract.number}" if lot.contract else ""),
           user=user, day=day, note=f"Задаток {lot.deposit_amount} руб. засчитан в оплату")
    return lot


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def auction_context(auction: A) -> dict:
    lots = []
    for lot in auction.lots.select_related("object").prefetch_related("applications__applicant"):
        apps = list(lot.applications.all())
        winner = next((a for a in apps if a.status == App.Status.WINNER), None)
        lots.append({
            "number": lot.number, "name": lot.object.name, "address": lot.object.address,
            "cadastral_number": lot.object.cadastral_number, "area": lot.area or lot.object.area or "",
            "start_price": lot.start_price, "step": lot.step_percent, "deposit": lot.deposit_amount,
            "lease_years": lot.lease_years or "", "status": lot.get_status_display(), "final_price": lot.final_price or "",
            "winner": str(winner.applicant) if winner else "", "fail_reason": lot.fail_reason,
            "participants": ", ".join(str(a.applicant) for a in apps if a.status in (App.Status.WINNER, App.Status.PARTICIPANT,
                                                                                    App.Status.ADMITTED)),
            "rejected": "; ".join(f"{a.applicant} — {a.reject_reason}" for a in apps if a.status == App.Status.REJECTED),
        })
    return {
        "auction": {
            "number": auction.number, "title": auction.title, "purpose": auction.get_purpose_display(),
            "form": auction.get_form_display().lower(), "electronic": auction.electronic, "platform": auction.platform,
            "publish_date": auction.publish_date, "applications_from": auction.applications_from,
            "applications_to": auction.applications_to, "auction_date": auction.auction_date,
            "notice_number": auction.notice_number, "notes": auction.notes,
        },
        "lots": lots,
        "rejected_text": "; ".join(f"лот {lot['number']}: {lot['rejected']}" for lot in lots if lot["rejected"]) or "нет",
        "today": timezone.localdate(),
    }


def offer_context(item: I) -> dict:
    obj, buyer = item.object, item.buyer
    return {
        "item": {"reg_number": obj.reg_number, "name": obj.name, "address": obj.address, "area": obj.area or "",
                 "cadastral_number": obj.cadastral_number, "price": item.appraisal_price or item.expected_price or "",
                 "installment_years": item.installment_years or "", "deadline": item.offer_deadline},
        "buyer": {"name": buyer.name if buyer else "", "inn": buyer.inn if buyer else "",
                  "address": (buyer.postal_address or buyer.legal_address) if buyer else ""},
        "today": timezone.localdate(),
    }


def summary(subsystem) -> dict:
    auctions = A.objects.filter(subsystem=subsystem)
    by_status = dict(auctions.values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
    items = I.objects.filter(plan__subsystem=subsystem)
    year = timezone.localdate().year
    return {
        "statuses": [{"code": c, "label": label, "count": by_status.get(c, 0)} for c, label in A.Status.choices],
        "plan_total": items.filter(plan__year_from__lte=year, plan__year_to__gte=year).count(),
        "sold_year": items.filter(status=I.Status.SOLD, sale_date__year=year).count(),
        "income_year": items.filter(status=I.Status.SOLD, sale_date__year=year).aggregate(s=Sum("sale_price"))["s"] or 0,
        "offers_overdue": items.filter(status=I.Status.OFFER_SENT, offer_deadline__lt=timezone.localdate()).count(),
        "deposits_due": App.objects.filter(lot__auction__subsystem=subsystem, deposit_returned_at=None,
                                           deposit_return_due__isnull=False).count(),
    }


def auctions_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Торги"
    ws.append(["Номер", "Предмет", "Форма", "Наименование", "Статус", "Извещение", "Дата торгов", "Лотов", "Итоговая сумма"])
    qs = queryset.annotate(n=Count("lots", distinct=True), total=Sum("lots__final_price",
                                                                     filter=Q(lots__status__in=(L.Status.SOLD, L.Status.CONTRACT))))
    for a in qs:
        ws.append([a.number, a.get_purpose_display(), a.get_form_display(), a.title, a.get_status_display(), a.notice_number,
                   a.auction_date, a.n, a.total or 0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

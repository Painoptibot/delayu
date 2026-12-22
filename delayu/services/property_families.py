"""P20. Бесплатное предоставление земельных участков семьям, имеющим трёх и более детей (ст. 39.5 ЗК РФ,
закон Краснодарского края от 26.12.2014 № 3085-КЗ).

Учёт граждан в порядке очереди; фонд участков — объекты реестра с правовым состоянием «Предоставление многодетным
семьям»; предложение участка первому по очереди, 30 дней на ответ; при согласии участок выбывает из реестра,
при отказе остаётся в фонде; вместо участка семья может выбрать денежную выплату.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from delayu.models_property import PropertyDisposal, PropertyLegalState, PropertyObject
from delayu.models_property_special import LandOffer, LargeFamily
from delayu.services import property_casework as cw

F = LargeFamily
Offer = LandOffer
ANSWER_DAYS = 30
MIN_CHILDREN = 3


class FamilyError(cw.CaseError):
    pass


@transaction.atomic
def register(subsystem, *, user=None, **fields) -> F:
    if fields.get("children", 0) < MIN_CHILDREN:
        raise FamilyError(f"На учёт принимаются семьи, имеющие {MIN_CHILDREN} и более детей")
    snils = fields.get("snils")
    if snils and F.objects.filter(subsystem=subsystem, snils=snils).exclude(status=F.Status.REMOVED).exists():
        raise FamilyError("Заявитель с этим СНИЛС уже состоит на учёте")
    last = F.objects.select_for_update().filter(subsystem=subsystem).aggregate(n=Max("queue_number"))["n"] or 0
    family = F.objects.create(subsystem=subsystem, queue_number=last + 1, status_date=fields.get("applied_at"), **fields)
    cw.log(family, f"Принята на учёт, № {family.queue_number}", user=user, day=family.applied_at)
    return family


def fund(subsystem, day: date | None = None):
    """Свободные участки фонда: в реестре, с правовым состоянием, без действующего предложения."""
    day = day or timezone.localdate()
    states = PropertyLegalState.objects.filter(kind=PropertyLegalState.Kind.LARGE_FAMILIES, date_from__lte=day).filter(
        Q(date_to__isnull=True) | Q(date_to__gt=day))
    busy = Offer.objects.filter(result__in=(Offer.Result.PENDING, Offer.Result.ACCEPTED)).values("plot_id")
    return (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
                                          kind=PropertyObject.Kind.LAND, legal_states__in=states)
            .exclude(pk__in=busy).distinct().order_by("reg_number"))


@transaction.atomic
def add_to_fund(obj: PropertyObject, *, day: date, user=None) -> PropertyLegalState:
    if obj.kind != PropertyObject.Kind.LAND or obj.status != PropertyObject.Status.ACTIVE:
        raise FamilyError("В фонд включается земельный участок, числящийся в реестре")
    if obj.legal_states.filter(kind=PropertyLegalState.Kind.LARGE_FAMILIES, date_to__isnull=True).exists():
        raise FamilyError("Участок уже в фонде")
    if obj.contract_items.filter(contract__status="active").exists():
        raise FamilyError("Участок обременён действующим договором")
    return PropertyLegalState.objects.create(object=obj, kind=PropertyLegalState.Kind.LARGE_FAMILIES, date_from=day,
                                             note="Перечень участков для многодетных семей")


def next_in_queue(subsystem, purpose: str | None = None):
    qs = F.objects.filter(subsystem=subsystem, status=F.Status.QUEUED)
    if purpose:
        qs = qs.filter(purpose=purpose)
    return qs.order_by("queue_number").first()


@transaction.atomic
def offer(family: F, plot: PropertyObject, *, day: date, user=None) -> LandOffer:
    if family.status != F.Status.QUEUED:
        raise FamilyError("Участок предлагается семье, состоящей на учёте")
    first = next_in_queue(family.subsystem, family.purpose)
    if first and first.pk != family.pk:
        raise FamilyError(f"Первая по очереди с этой целью — семья № {first.queue_number}")
    if not fund(family.subsystem, day).filter(pk=plot.pk).exists():
        raise FamilyError("Участок не входит в свободный фонд")
    proposal = Offer.objects.create(family=family, plot=plot, offered_at=day, answer_due=day + timedelta(days=ANSWER_DAYS))
    family.status, family.status_date = F.Status.OFFERED, day
    family.save(update_fields=["status", "status_date"])
    cw.log(family, f"Предложен участок {plot.reg_number} ({plot.cadastral_number})", user=user, day=day,
           note=f"Ответ до {proposal.answer_due:%d.%m.%Y}")
    return proposal


@transaction.atomic
def answer(proposal: LandOffer, *, accepted: bool, day: date, user=None) -> LandOffer:
    if proposal.result != Offer.Result.PENDING:
        raise FamilyError("Ответ уже получен")
    family = proposal.family
    if day > proposal.answer_due:
        proposal.result, proposal.answered_at = Offer.Result.EXPIRED, day
        proposal.save(update_fields=["result", "answered_at"])
        family.status, family.status_date = F.Status.QUEUED, day
        family.save(update_fields=["status", "status_date"])
        cw.log(family, "Срок ответа истёк — участок возвращён в фонд", user=user, day=day)
        return proposal
    proposal.result, proposal.answered_at = (Offer.Result.ACCEPTED if accepted else Offer.Result.DECLINED), day
    proposal.save(update_fields=["result", "answered_at"])
    family.status, family.status_date = (F.Status.OFFERED if accepted else F.Status.QUEUED), day
    family.save(update_fields=["status", "status_date"])
    cw.log(family, "Согласие на участок" if accepted else "Отказ от участка, семья остаётся в очереди", user=user, day=day)
    return proposal


@transaction.atomic
def allot(proposal: LandOffer, *, day: date, act_number: str, user=None) -> F:
    """Решение о предоставлении в собственность бесплатно: участок выбывает из реестра, семья снимается с учёта."""
    from delayu.models_property import PropertyBasisDocument
    from delayu.services.property_objects import exclude_object

    if proposal.result != Offer.Result.ACCEPTED:
        raise FamilyError("Предоставляется участок, на который получено согласие")
    if not act_number:
        raise FamilyError("Укажите номер постановления о предоставлении")
    family, plot = proposal.family, proposal.plot
    basis = PropertyBasisDocument.objects.create(
        subsystem=family.subsystem, kind=PropertyBasisDocument.Kind.RESOLUTION, number=act_number, date=day,
        title=f"О предоставлении земельного участка в собственность бесплатно {family.applicant}")
    exclude_object(plot, kind=PropertyDisposal.Kind.TRANSFER, day=day, basis=basis, author=user,
                   note=f"Многодетная семья, очередь № {family.queue_number}")
    family.status, family.status_date, family.plot = F.Status.ALLOTTED, day, plot
    family.save(update_fields=["status", "status_date", "plot"])
    cw.log(family, f"Участок {plot.reg_number} предоставлен, постановление {act_number}", user=user, day=day)
    return family


@transaction.atomic
def choose_payment(family: F, *, amount: Decimal, day: date, user=None) -> F:
    if family.status not in (F.Status.QUEUED, F.Status.OFFERED):
        raise FamilyError("Выплата выбирается семьёй, состоящей на учёте")
    if amount <= 0:
        raise FamilyError("Укажите сумму выплаты")
    Offer.objects.filter(family=family, result=Offer.Result.PENDING).update(result=Offer.Result.DECLINED, answered_at=day)
    family.status, family.status_date, family.payment_amount = F.Status.PAYMENT, day, amount
    family.save(update_fields=["status", "status_date", "payment_amount"])
    cw.log(family, f"Выбрана денежная выплата {amount} руб. вместо участка", user=user, day=day)
    return family


@transaction.atomic
def remove(family: F, *, reason: str, day: date, user=None) -> F:
    if family.status in (F.Status.ALLOTTED, F.Status.REMOVED, F.Status.PAYMENT):
        raise FamilyError("Семья уже снята с учёта")
    if not reason:
        raise FamilyError("Укажите основание снятия с учёта")
    Offer.objects.filter(family=family, result=Offer.Result.PENDING).update(result=Offer.Result.DECLINED, answered_at=day)
    family.status, family.status_date, family.removal_reason = F.Status.REMOVED, day, reason
    family.save(update_fields=["status", "status_date", "removal_reason"])
    cw.log(family, "Снята с учёта", user=user, day=day, note=reason)
    return family


def summary(subsystem) -> dict:
    qs = F.objects.filter(subsystem=subsystem)
    return {
        "queued": qs.filter(status=F.Status.QUEUED).count(),
        "offered": qs.filter(status=F.Status.OFFERED).count(),
        "allotted": qs.filter(status=F.Status.ALLOTTED).count(),
        "payment": qs.filter(status=F.Status.PAYMENT).count(),
        "fund": fund(subsystem).count(),
        "overdue": Offer.objects.filter(family__subsystem=subsystem, result=Offer.Result.PENDING,
                                    answer_due__lt=timezone.localdate()).count(),
    }


def queue_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Очередь"
    ws.append(["№ в очереди", "Заявитель", "Детей", "Цель", "Дата заявления", "Статус", "Дата статуса", "Участок"])
    for f in queryset.select_related("plot"):
        ws.append([f.queue_number, f.applicant, f.children, f.get_purpose_display(), f.applied_at, f.get_status_display(),
                   f.status_date, f.plot.cadastral_number if f.plot else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

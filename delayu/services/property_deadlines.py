"""Единый контроль сроков контура «Имущество»: сбор по модулям, уровни, уведомления исполнителю и руководителю."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.urls import reverse
from django.utils import timezone

SOON_DAYS = 3
HORIZON_DAYS = 30

OVERDUE, SOON, ON_TIME = "overdue", "soon", "ok"
LEVELS = {
    OVERDUE: ("Просрочено", "danger"),
    SOON: ("До 3 дней", "warning"),
    ON_TIME: ("В срок", "success"),
}


def level_of(due: date | datetime | None, today: date | None = None) -> str:
    if due is None:
        return ""
    if isinstance(due, datetime):
        due = timezone.localtime(due).date() if timezone.is_aware(due) else due.date()
    today = today or timezone.localdate()
    if due < today:
        return OVERDUE
    if due <= today + timedelta(days=SOON_DAYS):
        return SOON
    return ON_TIME


def badge(due, today: date | None = None) -> dict:
    """Для шаблонов: подпись, цвет и число дней до срока (отрицательное — просрочка)."""
    level = level_of(due, today)
    if not level:
        return {}
    if isinstance(due, datetime):
        due = timezone.localtime(due).date() if timezone.is_aware(due) else due.date()
    label, color = LEVELS[level]
    return {"level": level, "label": label, "color": color, "days": (due - (today or timezone.localdate())).days}


@dataclass
class Item:
    module: str
    kind: str
    title: str
    due: date
    url: str
    assignee: object = None
    note: str = ""
    level: str = field(default="")

    @property
    def color(self) -> str:
        return LEVELS[self.level][1] if self.level else "secondary"

    @property
    def level_label(self) -> str:
        return LEVELS[self.level][0] if self.level else ""

    @property
    def days(self) -> int:
        return (self.due - timezone.localdate()).days

    @property
    def days_abs(self) -> int:
        return abs(self.days)


def _day(value) -> date:
    if isinstance(value, datetime):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    return value


def _appeals(subsystem, until):
    from delayu.models_property_requests import PropertyAppeal as A

    qs = (A.objects.filter(subsystem=subsystem, status__in=("registered", "in_work"), deadline__lte=until)
          .select_related("assignee"))
    for a in qs:
        yield Item("P16", "Ответ на обращение", f"№ {a.number}: {a.summary[:90]}", a.deadline,
                   reverse("property-appeal-detail", args=[a.pk]), a.assignee, a.applicant_name)


def _control(subsystem, until):
    from delayu.models_property_control import ControlEvent, ControlViolation

    for v in (ControlViolation.objects.filter(event__subsystem=subsystem, status="prescribed", deadline__lte=until)
              .select_related("event__assignee")):
        yield Item("P15", "Устранение нарушения", f"Предписание {v.prescription_number or '—'} по мероприятию № {v.event.number}",
                   v.deadline, reverse("property-control-detail", args=[v.event_id]), v.event.assignee,
                   v.get_kind_display() if hasattr(v, "get_kind_display") else "")
    for e in (ControlEvent.objects.filter(subsystem=subsystem, status__in=("planned", "in_progress"), date_to__lte=until)
              .select_related("assignee")):
        yield Item("P15", "Завершение мероприятия", f"№ {e.number}: {e.address or e.cadastral_number}"[:120],
                   e.date_to, reverse("property-control-detail", args=[e.pk]), e.assignee)


def _decisions(subsystem, until):
    from delayu.models_property_casework import PropertyDecision as D

    for d in (D.objects.filter(subsystem=subsystem, status__in=("draft", "approval"), due_date__lte=until)
              .select_related("assignee")):
        yield Item("P13", "Решение по заявлению", f"№ {d.number}: {d.title[:90]}", d.due_date,
                   reverse("property-decision-detail", args=[d.pk]), d.assignee)


def _documents(subsystem, until):
    from delayu.models_property_docs import PropertyDocument as Doc

    for d in (Doc.objects.filter(subsystem=subsystem, status__in=("registered", "in_work", "approval"),
                                 due_date__lte=until).select_related("assignee")):
        yield Item("P07", "Исполнение документа", d.title[:110], d.due_date,
                   reverse("property-document-detail", args=[d.pk]), d.assignee, d.counterparty)


def _claims(subsystem, until, today):
    from delayu.models_property_claims import Claim, CourtHearing

    for c in (Claim.objects.filter(subsystem=subsystem, status__in=("sent", "delivered"), due_date__lte=until)
              .select_related("tenant", "author")):
        yield Item("P06", "Срок добровольной оплаты", f"Претензия № {c.number}: {c.tenant.name}"[:120], c.due_date,
                   reverse("property-claim-detail", args=[c.pk]), c.author, f"Долг {c.debt} руб.")
    hearings = (CourtHearing.objects.filter(lawsuit__subsystem=subsystem, starts_at__date__gte=today,
                                            starts_at__date__lte=until).select_related("lawsuit__lawyer"))
    for h in hearings:
        yield Item("P06", "Судебное заседание", f"Дело {h.lawsuit.case_number or h.lawsuit.number}: {h.lawsuit.court_name}"[:120],
                   _day(h.starts_at), reverse("property-lawsuit-detail", args=[h.lawsuit_id]), h.lawsuit.lawyer,
                   f"{timezone.localtime(h.starts_at):%H:%M}" if timezone.is_aware(h.starts_at) else "")


def _contracts(subsystem, today):
    from delayu.services.property_contracts import ending_soon

    for c in ending_soon(subsystem, today).select_related("tenant", "created_by"):
        yield Item("P03", "Окончание договора", f"Договор № {c.number}: {c.tenant.name}"[:120], c.date_to,
                   reverse("property-contract-detail", args=[c.pk]), c.created_by)


def _trades(subsystem, until):
    from delayu.models_property_trades import AuctionApplication, PrivatizationItem

    for i in (PrivatizationItem.objects.filter(plan__subsystem=subsystem, status="offer_sent", offer_deadline__lte=until)
              .select_related("object", "plan")):
        yield Item("P14", "Ответ арендатора на предложение (159-ФЗ)", str(i.object)[:120], i.offer_deadline,
                   reverse("property-privatization-plan", args=[i.plan_id]))
    for a in (AuctionApplication.objects.filter(lot__auction__subsystem=subsystem, deposit_paid_at__isnull=False,
                                                deposit_returned_at__isnull=True, deposit_return_due__lte=until)
              .select_related("applicant", "lot")):
        yield Item("P14", "Возврат задатка", f"{a.applicant.name}, лот {a.lot.number}"[:120], a.deposit_return_due,
                   reverse("property-auction-detail", args=[a.lot.auction_id]))


def _prev_records(subsystem, until):
    from delayu.models_property import PropertyPrevRecordCase as P

    for p in (P.objects.filter(subsystem=subsystem, stage="draft", objection_deadline__lte=until)
              .select_related("assignee")):
        yield Item("P01", "Окончание срока возражений (518-ФЗ)", f"№ {p.number}: {p.cadastral_number}", p.objection_deadline,
                   reverse("property-prev-detail", args=[p.pk]), p.assignee)


def _special(subsystem, until):
    from delayu.models_property_special import LandOffer, SpecialCase
    from delayu.services.property_special import (
        certificate_allowed_from,
        claim_allowed_from,
    )

    for c in SpecialCase.objects.filter(subsystem=subsystem, status__in=("accounted", "inheritance")).select_related("assignee"):
        due = claim_allowed_from(c) if c.status == "accounted" else certificate_allowed_from(c)
        if due and due <= until:
            kind = "Подать заявление в суд" if c.status == "accounted" else "Получить свидетельство о наследстве"
            yield Item("P19", kind, f"№ {c.number}: {c.name}"[:120], due,
                       reverse("property-special-detail", args=[c.pk]), c.assignee)
    for o in (LandOffer.objects.filter(family__subsystem=subsystem, result="pending", answer_due__lte=until)
              .select_related("family")):
        yield Item("P20", "Ответ семьи на предложение участка", o.family.applicant[:120], o.answer_due,
                   reverse("property-family-detail", args=[o.family_id]))


def collect(subsystem, *, modules=None, today: date | None = None, horizon: int = HORIZON_DAYS,
            assignee=None) -> list[Item]:
    """Открытые сроки по модулям: просроченные и наступающие в горизонте, сначала самые ранние."""
    today = today or timezone.localdate()
    until = today + timedelta(days=horizon)
    sources = [
        ("P16", lambda: _appeals(subsystem, until)),
        ("P15", lambda: _control(subsystem, until)),
        ("P13", lambda: _decisions(subsystem, until)),
        ("P07", lambda: _documents(subsystem, until)),
        ("P06", lambda: _claims(subsystem, until, today)),
        ("P03", lambda: _contracts(subsystem, today)),
        ("P14", lambda: _trades(subsystem, until)),
        ("P01", lambda: _prev_records(subsystem, until)),
        ("P19", lambda: _special(subsystem, until)),
    ]
    wanted = set(modules) if modules is not None else None
    items = []
    for code, source in sources:
        if wanted is not None and code not in wanted and not (code == "P19" and "P20" in wanted):
            continue
        for item in source():
            if wanted is not None and item.module not in wanted:
                continue
            if assignee is not None and item.assignee != assignee:
                continue
            item.level = level_of(item.due, today)
            items.append(item)
    items.sort(key=lambda i: (i.due, i.module))
    return items


def counts(items: list[Item]) -> dict:
    return {level: sum(1 for i in items if i.level == level) for level in LEVELS}


def notify(subsystem, today: date | None = None) -> dict:
    """In-app уведомления: исполнителю — о просрочке и сроках до 3 дней, администраторам контура — о просрочках.

    Без исполнителя сообщение получают все, кто вправе изменять данные модуля. Повтор в тот же день не создаётся.
    """
    from delayu.models import Notification, SubsystemMembership
    from delayu.services.access import membership_can

    today = today or timezone.localdate()
    members = [m for m in SubsystemMembership.objects.filter(subsystem=subsystem).select_related("user", "role")
               if m.user.is_active]
    managers = [m.user for m in members if m.role.is_subsystem_admin]
    sent = 0
    items = [i for i in collect(subsystem, today=today, horizon=SOON_DAYS) if i.level in (OVERDUE, SOON)]
    for item in items:
        overdue = item.level == OVERDUE
        title = f"{'Просрочено' if overdue else 'Срок ' + format(item.due, '%d.%m.%Y')}: {item.kind}"[:255]
        body = f"{item.title}. Срок {item.due:%d.%m.%Y}." + (f" {item.note}" if item.note else "")
        if item.assignee is not None and item.assignee.is_active:
            recipients = [item.assignee]
        else:
            recipients = [m.user for m in members if membership_can(m, item.module, "change")]
        if overdue:
            recipients += [u for u in managers if u not in recipients]
        level = Notification.Level.URGENT if overdue else Notification.Level.WARNING
        for user in recipients:
            if Notification.objects.filter(user=user, subsystem=subsystem, link=item.url, title=title,
                                           created_at__date=timezone.localdate()).exists():
                continue
            Notification.objects.create(user=user, subsystem=subsystem, title=title, body=body[:2000],
                                        link=item.url[:500], level=level)
            sent += 1
    return {"items": len(items), "sent": sent}

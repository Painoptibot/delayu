"""P19. Особый учёт имущества: бесхозяйное, выморочное, брошенное движимое, обращённое по решению суда.

Бесхозяйная недвижимость: учёт в Росреестре → через год (линейный объект — через 3 месяца) заявление в суд →
решение → регистрация права МО → включение в реестр (казна).
Выморочное: сведения о смерти (ЕГР ЗАГС) → наследственное дело → свидетельство не ранее 6 месяцев со дня смерти →
регистрация права → включение в реестр.
"""

from __future__ import annotations

import io
from datetime import date

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from delayu.models_property import PropertyBasisDocument, PropertyObject
from delayu.models_property_special import SpecialCase
from delayu.services import property_casework as cw

C = SpecialCase
K = C.Kind
S = C.Status
OPEN = (S.IDENTIFIED, S.ACCOUNTED, S.COURT, S.INHERITANCE, S.RIGHT)
OBJECT_KIND = {C.ObjectKind.LAND: PropertyObject.Kind.LAND, C.ObjectKind.BUILDING: PropertyObject.Kind.BUILDING,
               C.ObjectKind.STRUCTURE: PropertyObject.Kind.STRUCTURE, C.ObjectKind.PREMISE: PropertyObject.Kind.PREMISE,
               C.ObjectKind.MOVABLE: PropertyObject.Kind.MOVABLE, C.ObjectKind.VEHICLE: PropertyObject.Kind.VEHICLE}
MOVABLE_KINDS = (C.ObjectKind.MOVABLE, C.ObjectKind.VEHICLE)
INHERITANCE_MONTHS = 6


class SpecialError(cw.CaseError):
    pass


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    for d in (day.day, 30, 29, 28):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    return day


def claim_allowed_from(case: C) -> date | None:
    if case.kind != K.OWNERLESS or case.accounted_at is None:
        return None
    return _add_months(case.accounted_at, 3 if case.linear else 12)


def certificate_allowed_from(case: C) -> date | None:
    if case.kind != K.ESCHEAT or case.death_date is None:
        return None
    return _add_months(case.death_date, INHERITANCE_MONTHS)


@transaction.atomic
def open_case(subsystem, *, user=None, **fields) -> C:
    kind = fields["kind"]
    if kind == K.OWNERLESS and fields.get("object_kind") in MOVABLE_KINDS:
        raise SpecialError("Бесхозяйной недвижимостью может быть только недвижимая вещь")
    if kind == K.MOVABLE and fields.get("object_kind") not in MOVABLE_KINDS:
        raise SpecialError("Брошенной может быть только движимая вещь")
    if kind == K.ESCHEAT and not fields.get("owner"):
        raise SpecialError("Укажите наследодателя")
    cad = fields.get("cadastral_number")
    if cad and C.objects.filter(subsystem=subsystem, cadastral_number=cad, status__in=OPEN).exists():
        raise SpecialError(f"По объекту {cad} уже ведётся дело")
    if cad and PropertyObject.objects.filter(subsystem=subsystem, cadastral_number=cad,
                                             status=PropertyObject.Status.ACTIVE).exists():
        raise SpecialError(f"Объект {cad} уже в реестре муниципального имущества")
    identified = fields.setdefault("identified_at", timezone.localdate())
    case = C.objects.create(subsystem=subsystem, number=cw.next_number(subsystem, "special", "ОУ", identified.year), **fields)
    cw.log(case, f"Выявлено: {case.get_kind_display()}", user=user, day=identified, note=case.source)
    if kind == K.ESCHEAT and case.owner_id:
        from delayu.services.property_persons import death_of

        death = death_of(case.owner)
        if death and not case.death_date:
            case.death_date = death
            case.save(update_fields=["death_date"])
            cw.log(case, f"Дата смерти по ЕГР ЗАГС: {death:%d.%m.%Y}", user=user)
    return case


def _require(case: C, *statuses, kinds=None):
    if case.status not in statuses:
        raise SpecialError(f"Действие недоступно на стадии «{case.get_status_display()}»")
    if kinds and case.kind not in kinds:
        raise SpecialError("Действие не предусмотрено для этого вида дела")


@transaction.atomic
def account(case: C, *, day: date, number: str, user=None) -> C:
    """Постановка бесхозяйной недвижимости на учёт органом регистрации прав."""
    _require(case, S.IDENTIFIED, kinds=(K.OWNERLESS,))
    if not number:
        raise SpecialError("Укажите номер записи об учёте в ЕГРН")
    case.status, case.accounted_at, case.accounted_number = S.ACCOUNTED, day, number
    case.save(update_fields=["status", "accounted_at", "accounted_number"])
    cw.log(case, f"Принято на учёт как бесхозяйное, запись {number}", user=user, day=day,
           note=f"Заявление в суд — не ранее {claim_allowed_from(case):%d.%m.%Y}")
    return case


@transaction.atomic
def file_claim(case: C, *, day: date, court: str, court_case: str = "", user=None) -> C:
    _require(case, S.ACCOUNTED, S.IDENTIFIED, kinds=(K.OWNERLESS, K.MOVABLE, K.COURT))
    if case.kind == K.OWNERLESS:
        if case.status != S.ACCOUNTED:
            raise SpecialError("Сначала объект принимается на учёт как бесхозяйный")
        allowed = claim_allowed_from(case)
        if day < allowed:
            raise SpecialError(f"Заявление о признании права подаётся не ранее {allowed:%d.%m.%Y}")
    if not court:
        raise SpecialError("Укажите суд")
    case.status, case.claim_date, case.court, case.court_case = S.COURT, day, court, court_case
    case.save(update_fields=["status", "claim_date", "court", "court_case"])
    cw.log(case, f"Заявление подано в {court}", user=user, day=day, note=court_case)
    return case


@transaction.atomic
def court_decision(case: C, *, day: date, user=None) -> C:
    _require(case, S.COURT)
    if case.claim_date and day < case.claim_date:
        raise SpecialError("Решение не может быть раньше заявления")
    case.status, case.court_decision_date = S.RIGHT, day
    case.save(update_fields=["status", "court_decision_date"])
    cw.log(case, "Решение суда о признании права МО вступило в силу", user=user, day=day)
    return case


@transaction.atomic
def open_inheritance(case: C, *, notary: str, inheritance_case: str, day: date, user=None) -> C:
    _require(case, S.IDENTIFIED, kinds=(K.ESCHEAT,))
    if not notary:
        raise SpecialError("Укажите нотариуса")
    if case.death_date is None:
        raise SpecialError("Нет даты смерти наследодателя — запросите ЕГР ЗАГС")
    case.status, case.notary, case.inheritance_case = S.INHERITANCE, notary, inheritance_case
    case.save(update_fields=["status", "notary", "inheritance_case"])
    cw.log(case, f"Заявление нотариусу {notary}", user=user, day=day,
           note=f"Свидетельство — не ранее {certificate_allowed_from(case):%d.%m.%Y}")
    return case


@transaction.atomic
def certificate(case: C, *, number: str, day: date, user=None) -> C:
    _require(case, S.INHERITANCE)
    allowed = certificate_allowed_from(case)
    if day < allowed:
        raise SpecialError(f"Свидетельство выдаётся не ранее {allowed:%d.%m.%Y} (6 месяцев со дня открытия наследства)")
    if not number:
        raise SpecialError("Укажите номер свидетельства")
    case.status, case.certificate_number, case.certificate_date = S.RIGHT, number, day
    case.save(update_fields=["status", "certificate_number", "certificate_date"])
    cw.log(case, f"Свидетельство о праве на наследство {number}", user=user, day=day)
    return case


@transaction.atomic
def include(case: C, *, day: date, right_number: str = "", user=None) -> PropertyObject:
    """Регистрация права МО и включение объекта в реестр (в казну)."""
    _require(case, S.RIGHT)
    immovable = case.object_kind not in MOVABLE_KINDS
    if immovable and not right_number:
        raise SpecialError("Укажите номер регистрации права МО в ЕГРН")
    from delayu.services.property_objects import include_object

    if case.kind == K.ESCHEAT:
        basis = PropertyBasisDocument.objects.create(
            subsystem=case.subsystem, kind=PropertyBasisDocument.Kind.OTHER, number=case.certificate_number,
            date=case.certificate_date, issuer=case.notary, title="Свидетельство о праве на наследство по закону")
    else:
        basis = PropertyBasisDocument.objects.create(
            subsystem=case.subsystem, kind=PropertyBasisDocument.Kind.COURT, number=case.court_case,
            date=case.court_decision_date, issuer=case.court, title="Решение суда о признании права муниципальной собственности")
    fields = {"name": case.name, "address": case.address, "cadastral_number": case.cadastral_number,
              "in_treasury": True, "purpose": ""}
    if case.area is not None:
        fields["area"] = case.area
    obj = include_object(case.subsystem, kind=OBJECT_KIND[case.object_kind], fields=fields, attrs={}, included_at=day,
                         basis=basis, author=user)
    case.status, case.object, case.right_number, case.right_date = S.INCLUDED, obj, right_number, day
    case.save(update_fields=["status", "object", "right_number", "right_date"])
    cw.log(case, f"Включено в реестр: {obj.reg_number} (казна)", user=user, day=day)
    return obj


@transaction.atomic
def close(case: C, *, reason: str, user=None, day: date | None = None) -> C:
    _require(case, *OPEN)
    if not reason:
        raise SpecialError("Укажите основание снятия")
    case.status, case.close_reason = S.CLOSED, reason
    case.save(update_fields=["status", "close_reason"])
    cw.log(case, "Дело закрыто", user=user, day=day, note=reason)
    return case


def due_claims(subsystem, day: date | None = None):
    """Бесхозяйные объекты, по которым срок ожидания истёк, а заявление в суд не подано."""
    day = day or timezone.localdate()
    cases = C.objects.filter(subsystem=subsystem, kind=K.OWNERLESS, status=S.ACCOUNTED)
    return [c for c in cases if claim_allowed_from(c) <= day]


def summary(subsystem) -> dict:
    qs = C.objects.filter(subsystem=subsystem)
    by_status = dict(qs.values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
    by_kind = dict(qs.filter(status__in=OPEN).values_list("kind").annotate(n=Count("pk")).values_list("kind", "n"))
    return {
        "statuses": [{"code": c, "label": label, "count": by_status.get(c, 0)} for c, label in S.choices],
        "kinds": [{"code": c, "label": label, "count": by_kind.get(c, 0)} for c, label in K.choices],
        "due_claims": len(due_claims(subsystem)),
        "year_included": qs.filter(status=S.INCLUDED, right_date__year=timezone.localdate().year).count(),
    }


def cases_xlsx(queryset) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Особый учёт"
    ws.append(["Номер", "Вид", "Стадия", "Объект", "Кадастровый номер", "Адрес", "Выявлено", "На учёте с",
               "Иск/наследство с", "Суд / нотариус", "Право МО", "Реестровый номер"])
    for c in queryset.select_related("object"):
        ws.append([c.number, c.get_kind_display(), c.get_status_display(), c.name, c.cadastral_number, c.address,
                   c.identified_at, c.accounted_at, claim_allowed_from(c) or certificate_allowed_from(c),
                   c.court or c.notary, c.right_date, c.object.reg_number if c.object else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

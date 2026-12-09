"""Часы, одно дело, поиск, неделя и сигналы контура ИРГИГ."""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from delayu.models_irgig import (
    IrgigAgencyRequest,
    IrgigAssignment,
    IrgigCaseEvent,
    IrgigChannelExchange,
    IrgigKrtContract,
    IrgigKrtPaper,
    IrgigMuniPackage,
    IrgigNote,
    IrgigPzzDocument,
    IrgigWorkGroup,
)
from delayu.services.irgig_contracts import STAGE_ORDER, stage_index

ORIGIN = {
    "sample": "Учебные",
    "institute": "Таблица института",
    "gisogd": "Выгрузка ГИСОГД",
}
STAGE_COLOR = {
    "intake": "islands#grayIcon",
    "note": "islands#blueIcon",
    "agencies": "islands#orangeIcon",
    "wg": "islands#violetIcon",
    "contract": "islands#darkGreenIcon",
    "dpt": "islands#darkBlueIcon",
    "addendum": "islands#oliveIcon",
    "build": "islands#greenIcon",
}
PZZ_COLOR = {
    "intake": "islands#grayCircleIcon",
    "flk": "islands#yellowCircleIcon",
    "review": "islands#blueCircleIcon",
    "remarks": "islands#redCircleIcon",
    "approved": "islands#darkGreenCircleIcon",
}


def origin_label(code: str) -> str:
    return ORIGIN.get(code or "sample", "Учебные")


def clock_for(contract: IrgigKrtContract, today=None) -> dict:
    today = today or timezone.localdate()
    if contract.stage == IrgigKrtContract.Stage.DPT and contract.dpt_started_on:
        left = (contract.dpt_started_on + timedelta(days=183) - today).days
        return {"left": left, "text": f"ДПТ: {left} дн. из 183", "limit": "6 месяцев"}
    if contract.signed_on:
        return {"left": None, "text": f"Договор {contract.signed_on:%d.%m.%Y}", "limit": "заключён"}
    if contract.opened_on:
        left = (contract.opened_on + timedelta(days=70) - today).days
        return {"left": left, "text": f"{left} дн. до 70", "limit": "70 дней"}
    return {"left": None, "text": contract.term_label or "даты старта нет", "limit": "нет даты"}


def agency_left(row: IrgigAgencyRequest, today=None) -> int | None:
    if not row.sent_on or row.status == IrgigAgencyRequest.Status.ANSWERED:
        return None
    today = today or timezone.localdate()
    return (row.sent_on + timedelta(days=row.term_days) - today).days


def next_stage(stage: str) -> str | None:
    index = stage_index(stage)
    if index + 1 >= len(STAGE_ORDER):
        return None
    return STAGE_ORDER[index + 1]


def record_event(subsystem, case_number, actor, action, comment=""):
    return IrgigCaseEvent.objects.create(
        subsystem=subsystem,
        case_number=case_number,
        actor=actor[:120],
        action=action[:255],
        comment=(comment or "")[:500],
    )


def advance_contract(contract, *, actor: str, comment: str):
    comment = (comment or "").strip()
    if not comment:
        raise ValueError("Нужен комментарий к смене шага")
    target = next_stage(contract.stage)
    if not target:
        raise ValueError("Дальше шага нет: реализация последняя")
    previous = contract.get_stage_display()
    contract.stage = target
    contract.save(update_fields=["stage"])
    record_event(
        contract.subsystem,
        contract.number,
        actor,
        f"Шаг: {previous} → {contract.get_stage_display()}",
        comment,
    )
    return contract


def checklist_gaps(package: IrgigMuniPackage) -> list[str]:
    gaps = []
    if not (package.completeness or "").strip():
        gaps.append("нет описания комплекта")
    if "пзз" in (package.kind or "").lower():
        document = IrgigPzzDocument.objects.filter(
            subsystem=package.subsystem, municipality=package.municipality
        ).first()
        if document is None:
            gaps.append("нет карточки ПЗЗ")
        else:
            if document.changed_vector and not document.vector_ok:
                gaps.append("вектор версии не проверен")
            if document.changed_raster and not document.raster_ok:
                gaps.append("растр версии не проверен")
            if document.changed_semantics and not document.semantics_ok:
                gaps.append("семантика версии не проверена")
            if not document.attributes_ok:
                gaps.append("нет таблицы атрибутов")
    return gaps


def accept_package(package: IrgigMuniPackage, *, actor: str):
    gaps = checklist_gaps(package)
    if gaps:
        record_event(
            package.subsystem,
            package.case_number or package.municipality,
            actor,
            "Приём отклонён",
            "; ".join(gaps),
        )
        raise ValueError("Принять нельзя: " + "; ".join(gaps))
    package.status = IrgigMuniPackage.Status.ACCEPTED
    package.save(update_fields=["status"])
    record_event(
        package.subsystem,
        package.case_number or package.municipality,
        actor,
        "Пакет принят",
        package.subject,
    )
    return package


def municipality_letter(package: IrgigMuniPackage) -> str:
    remark = package.remark or "Замечаний по тексту пока нет."
    return (
        f"Администрации муниципального образования {package.municipality}.\n"
        f"По пакету «{package.subject}» ({package.kind}).\n"
        f"Комплект: {package.completeness}.\n"
        f"{remark}\n"
        "Статус рассмотрения виден в этом контуре. Кабинет муниципалитета ещё не подключён."
    )


def record_agency_answer(row: IrgigAgencyRequest, *, actor: str, position: str):
    text = (position or "").strip()
    if not text:
        raise ValueError("Нужна позиция ведомства: без неё свод по этому вопросу не закрывается")
    row.position = text[:255]
    row.status = IrgigAgencyRequest.Status.ANSWERED
    row.answered_on = timezone.localdate()
    row.save(update_fields=["position", "status", "answered_on"])
    record_event(row.subsystem, row.case_number, actor, f"Ответ: {row.agency}", text)
    return row


def present_agency(row: IrgigAgencyRequest) -> dict:
    left = agency_left(row)
    if row.status == IrgigAgencyRequest.Status.ANSWERED:
        clock = f"ответ {row.answered_on:%d.%m.%Y}" if row.answered_on else "позиция записана"
        nxt = "Позиция в карточке. Следующий шаг института — перенести её в свод по делу."
        tone = "success"
    elif row.status == IrgigAgencyRequest.Status.ESCALATED or (left is not None and left < 0):
        clock = f"просрочка {abs(left)} дн." if left is not None and left < 0 else "срок вышел"
        nxt = "Ответа нет. Свод по этому вопросу не закрывается. Эскалация видна департаменту в «Сегодня»."
        tone = "danger"
    elif left is not None:
        clock = f"осталось {left} дн. из {row.term_days}"
        nxt = "Ждём позицию. Запрос в ведомство отсюда не уходит: канал не подключён, факт лежит в карточке."
        tone = "warning"
    else:
        clock = "дата запроса не указана"
        nxt = "Поставьте дату запроса, иначе часы 10 или 30 дней не идут."
        tone = ""
    request = (row.request_text or "").strip() or (
        f"По делу {row.case_number}. Институту нужна позиция: {row.subject or row.agency}. "
        f"Срок {row.term_days} дн. Учебная фиксация, в ведомство не отправлено."
    )
    answer = (row.position or "").strip() or "Позиции ещё нет."
    return {
        "pk": row.pk,
        "title": f"{row.case_number} · {row.subject or row.agency}",
        "meta": f"{row.agency} · {row.get_lane_display()} · лимит {row.term_days} дн. · {clock}",
        "status": row.get_status_display(),
        "tone": tone,
        "href": reverse("arch-contract", args=[_contract_pk(row)]) + "?tab=agencies" if _contract_pk(row) else "",
        "left_label": "Запрос",
        "left_who": "ИРГИГ",
        "left_when": row.sent_on.strftime("%d.%m.%Y") if row.sent_on else "дата не стоит",
        "left_body": request,
        "right_label": "Ответ",
        "right_who": row.agency,
        "right_when": row.answered_on.strftime("%d.%m.%Y") if row.answered_on else "ещё нет",
        "right_body": answer,
        "next": nxt,
        "can_answer": row.status != IrgigAgencyRequest.Status.ANSWERED,
        "left_days": left,
    }


def _contract_pk(row: IrgigAgencyRequest):
    found = IrgigKrtContract.objects.filter(subsystem=row.subsystem, number=row.case_number).values_list("pk", flat=True).first()
    return found


def escalate_agency(row: IrgigAgencyRequest, *, actor: str):
    left = agency_left(row)
    if left is None or left >= 0:
        raise ValueError("Срок ответа ещё не вышел")
    row.status = IrgigAgencyRequest.Status.ESCALATED
    row.save(update_fields=["status"])
    record_event(row.subsystem, row.case_number, actor, f"Эскалация: {row.agency}", f"просрочка {abs(left)} дн.")
    return row


def auto_escalate(subsystem):
    """Молчание после срока само становится эскалацией, без кнопки."""
    for row in IrgigAgencyRequest.objects.filter(subsystem=subsystem).exclude(
        status__in=(IrgigAgencyRequest.Status.ANSWERED, IrgigAgencyRequest.Status.ESCALATED)
    ):
        left = agency_left(row)
        if left is None or left >= 0:
            continue
        row.status = IrgigAgencyRequest.Status.ESCALATED
        row.save(update_fields=["status"])
        record_event(
            subsystem,
            row.case_number,
            "срок",
            f"Эскалация: {row.agency}",
            f"ответа нет, просрочка {abs(left)} дн.",
        )


def search_contour(subsystem, query: str) -> list[dict]:
    text = (query or "").strip()
    if len(text) < 2:
        return []
    found = []
    contracts = IrgigKrtContract.objects.filter(subsystem=subsystem).filter(
        Q(number__icontains=text) | Q(municipality__icontains=text) | Q(holder__icontains=text) | Q(title__icontains=text)
    )
    for row in contracts[:20]:
        found.append({"kind": "Договор", "title": f"{row.number} {row.title}", "url": reverse("arch-contract", args=[row.pk])})
    for row in IrgigPzzDocument.objects.filter(subsystem=subsystem).filter(
        Q(number__icontains=text) | Q(municipality__icontains=text)
    )[:20]:
        found.append({"kind": "ПЗЗ", "title": f"{row.number} {row.municipality}", "url": reverse("arch-pzz")})
    for row in IrgigAssignment.objects.filter(subsystem=subsystem).filter(
        Q(number__icontains=text) | Q(title__icontains=text) | Q(source__icontains=text)
    )[:20]:
        found.append({"kind": "Поручение", "title": f"{row.number} {row.title}", "url": reverse("arch-assignments")})
    return found


def _contract_url(row):
    return reverse("arch-contract", args=[row.pk])


def today_items(subsystem, role_code: str) -> list[dict]:
    today = timezone.localdate()
    items = []
    contracts = IrgigKrtContract.objects.filter(subsystem=subsystem)
    if role_code == "arch_dept":
        contracts = contracts.exclude(risk=IrgigKrtContract.Risk.OK)
    else:
        contracts = contracts.exclude(stage=IrgigKrtContract.Stage.BUILD)
    for row in contracts:
        tick = clock_for(row, today)
        hot = (tick["left"] is not None and tick["left"] < 0) or row.risk == IrgigKrtContract.Risk.LATE
        if role_code == "arch_dept" or hot or row.stage != IrgigKrtContract.Stage.BUILD:
            if role_code == "arch_dept" and not hot and row.risk == IrgigKrtContract.Risk.OK:
                continue
            items.append({
                "kind": "Договор" if role_code != "arch_dept" else "Срок",
                "title": f"{row.number} · {tick['text']}",
                "url": _contract_url(row),
                "hot": hot,
            })
    for row in IrgigAgencyRequest.objects.filter(subsystem=subsystem).exclude(status="answered"):
        left = agency_left(row, today)
        if left is None or left >= 0:
            if row.status != IrgigAgencyRequest.Status.ESCALATED:
                continue
        items.append({
            "kind": "Ведомство",
            "title": f"{row.case_number} · {row.agency}",
            "url": reverse("arch-agencies"),
            "hot": True,
        })
    for row in IrgigPzzDocument.objects.filter(subsystem=subsystem):
        if row.status == IrgigPzzDocument.Status.REMARKS or "просроч" in (row.review_label or ""):
            items.append({
                "kind": "ПЗЗ",
                "title": f"{row.number} · {row.get_status_display()}",
                "url": reverse("arch-pzz"),
                "hot": True,
            })
    owners = ("Департамент",) if role_code == "arch_dept" else ("ИРГИГ",)
    for row in IrgigAssignment.objects.filter(subsystem=subsystem, status=IrgigAssignment.Status.LATE, owner__in=owners):
        items.append({
            "kind": "Поручение",
            "title": f"{row.number} · {row.title}",
            "url": reverse("arch-assignments"),
            "hot": True,
        })
    items.sort(key=lambda item: (not item["hot"], item["kind"]))
    return items


CALENDAR_KINDS = (
    ("contract", "Договор, 70 дней", "#0d6a6a"),
    ("dpt", "ДПТ, 6 месяцев", "#7367f0"),
    ("agency", "Ведомство, 10 или 30 дней", "#c45c26"),
    ("assignment", "Поручение", "#3d4a5c"),
    ("pzz", "Пересмотр ПЗЗ", "#2e7d4f"),
)
_OVERDUE_COLOR = "#ff4c51"


def _calendar_event(kind, title, due, url, today):
    overdue = due < today
    color = _OVERDUE_COLOR if overdue else dict((code, paint) for code, _label, paint in CALENDAR_KINDS)[kind]
    prefix = "Просрочка · " if overdue else ""
    return {
        "id": f"{kind}-{title}-{due.isoformat()}",
        "title": f"{prefix}{title}",
        "start": due.isoformat(),
        "allDay": True,
        "url": url,
        "backgroundColor": color,
        "borderColor": color,
        "textColor": "#ffffff",
        "extendedProps": {"calendar": kind, "overdue": overdue},
    }


def control_calendar(subsystem, role_code: str, mine: bool) -> dict:
    """Контрольные даты контура в формате календаря ДелаЮ."""
    today = timezone.localdate()
    contracts = {row.number: row for row in IrgigKrtContract.objects.filter(subsystem=subsystem)}
    events = []
    rows = []
    for row in contracts.values():
        if row.signed_on is None and row.opened_on:
            due = row.opened_on + timedelta(days=70)
            events.append(_calendar_event(
                "contract",
                f"{row.number} · договор",
                due,
                _contract_url(row),
                today,
            ))
            rows.append({"kind": "contract", "owner": "Департамент", "due": due, "title": f"{row.number} · 70 дней до договора", "url": _contract_url(row)})
        if row.stage == IrgigKrtContract.Stage.DPT and row.dpt_started_on:
            due = row.dpt_started_on + timedelta(days=183)
            events.append(_calendar_event(
                "dpt",
                f"{row.number} · ДПТ",
                due,
                _contract_url(row),
                today,
            ))
            rows.append({"kind": "dpt", "owner": "ИРГИГ", "due": due, "title": f"{row.number} · 6 месяцев на ДПТ", "url": _contract_url(row)})
    for row in IrgigAgencyRequest.objects.filter(subsystem=subsystem).exclude(status=IrgigAgencyRequest.Status.ANSWERED):
        if not row.sent_on:
            continue
        due = row.sent_on + timedelta(days=row.term_days)
        contract = contracts.get(row.case_number)
        url = (_contract_url(contract) + "?tab=agencies") if contract else reverse("arch-agencies")
        events.append(_calendar_event("agency", f"{row.case_number} · {row.agency}", due, url, today))
        rows.append({"kind": "agency", "owner": "ИРГИГ", "due": due, "title": f"{row.case_number} · {row.agency}", "url": url})
    for row in IrgigAssignment.objects.filter(subsystem=subsystem).exclude(status=IrgigAssignment.Status.DONE):
        if not row.due_on:
            continue
        url = reverse("arch-assignments")
        events.append(_calendar_event("assignment", f"{row.number} · {row.title}", row.due_on, url, today))
        rows.append({"kind": "assignment", "owner": row.owner, "due": row.due_on, "title": f"{row.number} · {row.title}", "url": url})
    for row in IrgigPzzDocument.objects.filter(subsystem=subsystem).exclude(status=IrgigPzzDocument.Status.APPROVED):
        if not row.review_due:
            continue
        url = reverse("arch-pzz")
        events.append(_calendar_event("pzz", f"{row.number} · пересмотр", row.review_due, url, today))
        rows.append({"kind": "pzz", "owner": "ИРГИГ", "due": row.review_due, "title": f"{row.number} · пересмотр ПЗЗ", "url": url})
    if mine:
        def keep(row):
            if role_code == "arch_dept":
                return row["kind"] in {"contract", "dpt"} or "Департамент" in (row["owner"] or "")
            return row["kind"] != "contract"

        rows = [row for row in rows if keep(row)]
        kept = {(row["kind"], row["due"].isoformat(), row["url"]) for row in rows}
        events = [
            event for event in events
            if (event["extendedProps"]["calendar"], event["start"], event["url"]) in kept
        ]
    rows.sort(key=lambda row: (row["due"] >= today, row["due"]))
    burning = []
    for row in rows:
        if row["due"] > today + timedelta(days=7):
            continue
        burning.append({
            "title": row["title"],
            "url": row["url"],
            "when": row["due"].strftime("%d.%m.%Y"),
            "hot": row["due"] < today,
        })
    return {
        "events": events,
        "burning": burning[:8],
        "kinds": [{"code": code, "label": label, "color": color} for code, label, color in CALENDAR_KINDS],
    }


def week_metrics(subsystem) -> dict:
    today = timezone.localdate()
    contracts = list(IrgigKrtContract.objects.filter(subsystem=subsystem))
    spans = [
        (row.signed_on - row.opened_on).days
        for row in contracts
        if row.signed_on and row.opened_on and row.signed_on >= row.opened_on
    ]
    expertise = round(sum(spans) / len(spans)) if spans else None
    pzz = list(IrgigPzzDocument.objects.filter(subsystem=subsystem))
    returns = sum(1 for row in pzz if row.status == IrgigPzzDocument.Status.REMARKS or "просроч" in (row.review_label or ""))
    packages = list(IrgigMuniPackage.objects.filter(subsystem=subsystem))
    through = sum(1 for row in packages if row.status != IrgigMuniPackage.Status.RECEIVED)
    late = sum(1 for row in contracts if (clock_for(row, today)["left"] or 0) < 0 or row.risk == IrgigKrtContract.Risk.LATE)
    return {
        "expertise": expertise if expertise is not None else "нет закрытых",
        "returns": f"{returns} из {len(pzz) or 0}",
        "window": f"{through} из {len(packages) or 0}",
        "late": late,
        "origin": "Учебные",
    }


def map_points(subsystem) -> list[dict]:
    points = []
    for row in IrgigKrtContract.objects.filter(subsystem=subsystem, lat__isnull=False):
        points.append({
            "lat": float(row.lat),
            "lng": float(row.lng),
            "title": f"{row.number} {row.title} · {row.get_stage_display()}",
            "preset": STAGE_COLOR.get(row.stage, "islands#blueIcon"),
            "url": _contract_url(row),
            "layer": "krt",
        })
    for row in IrgigPzzDocument.objects.filter(subsystem=subsystem, lat__isnull=False):
        points.append({
            "lat": float(row.lat),
            "lng": float(row.lng),
            "title": f"{row.number} {row.municipality} · {row.get_status_display()}",
            "preset": PZZ_COLOR.get(row.status, "islands#grayCircleIcon"),
            "url": reverse("arch-pzz"),
            "layer": "pzz",
        })
    return points


_STEP_ROLE = {
    "intake": "arch_irgig",
    "note": "arch_irgig",
    "agencies": "arch_irgig",
    "wg": "arch_irgig",
    "contract": "arch_dept",
    "dpt": "arch_irgig",
    "addendum": "arch_irgig",
}


def _notify_role(subsystem, role_code: str, title: str, body: str, link: str):
    from delayu.models import Notification, SubsystemMembership

    memberships = SubsystemMembership.objects.filter(
        subsystem=subsystem, role__code=role_code
    ).select_related("user")
    for membership in memberships:
        if Notification.objects.filter(
            user=membership.user, subsystem=subsystem, title=title, is_read=False
        ).exists():
            continue
        Notification.objects.create(
            user=membership.user,
            subsystem=subsystem,
            title=title,
            body=body,
            link=link,
            level=Notification.Level.URGENT,
        )


def ensure_overdue_notices(subsystem, user=None):
    """Получатель — роль, чей шаг горит, а не тот, кто открыл экран."""
    today = timezone.localdate()
    for row in IrgigKrtContract.objects.filter(subsystem=subsystem):
        tick = clock_for(row, today)
        if tick["left"] is None or tick["left"] >= 0:
            continue
        role = _STEP_ROLE.get(row.stage)
        if not role:
            continue
        _notify_role(subsystem, role, f"Просрочка {row.number}", tick["text"], _contract_url(row))
    for row in IrgigAgencyRequest.objects.filter(subsystem=subsystem).exclude(
        status=IrgigAgencyRequest.Status.ANSWERED
    ):
        left = agency_left(row, today)
        if left is None or left >= 0:
            continue
        _notify_role(
            subsystem,
            "arch_irgig",
            f"Ведомство молчит {row.case_number}: {row.agency[:48]}",
            f"{row.agency}: {abs(left)} дн. после срока",
            reverse("arch-agencies"),
        )
    for row in IrgigAssignment.objects.filter(subsystem=subsystem, status=IrgigAssignment.Status.LATE):
        role = "arch_dept" if "Департамент" in (row.owner or "") else "arch_irgig"
        _notify_role(
            subsystem,
            role,
            f"Поручение {row.number}",
            row.title,
            reverse("arch-assignments"),
        )


def case_bundle(contract: IrgigKrtContract) -> dict:
    number = contract.number
    subsystem = contract.subsystem
    auto_escalate(subsystem)
    pzz = IrgigPzzDocument.objects.filter(subsystem=subsystem, municipality=contract.municipality)
    return {
        "clock": clock_for(contract),
        "next_stage": next_stage(contract.stage),
        "next_label": dict(IrgigKrtContract.Stage.choices).get(next_stage(contract.stage) or "", ""),
        "notes": list(IrgigNote.objects.filter(subsystem=subsystem, number=number)),
        "agencies": [
            present_agency(row)
            for row in IrgigAgencyRequest.objects.filter(subsystem=subsystem, case_number=number)
        ],
        "packages": [
            {"row": row, "letter": municipality_letter(row), "gaps": checklist_gaps(row)}
            for row in IrgigMuniPackage.objects.filter(subsystem=subsystem).filter(
                Q(case_number=number) | Q(municipality=contract.municipality)
            ).distinct()
        ],
        "exchanges": list(
            IrgigChannelExchange.objects.filter(subsystem=subsystem).filter(
                Q(related=number) | Q(related__in=[item.number for item in pzz])
            )
        ),
        "papers": list(IrgigKrtPaper.objects.filter(subsystem=subsystem, case_number=number)),
        "group": IrgigWorkGroup.objects.filter(subsystem=subsystem, case_number=number).first(),
        "events": list(IrgigCaseEvent.objects.filter(subsystem=subsystem, case_number=number)[:30]),
        "pzz": list(pzz),
        "origin": origin_label(contract.origin),
        "good_faith_visible": bool(contract.good_faith and contract.good_faith_source),
    }

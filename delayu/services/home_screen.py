"""Сборка главной: заголовок, входы и фразы ленты без лишних проходов по KPI."""

from collections import Counter

from django.db.models import Count
from django.db.models.functions import TruncMonth, TruncYear

from delayu.models import (
    Correspondence,
    FuelApplication,
    FuelAzsStation,
    HousingAppeal,
    HousingCitizen,
    HousingContract,
    HousingContractVisit,
    HousingInspection,
    HousingPersonalAccount,
    HousingQueueCase,
    InvestInvestor,
    InvestProject,
    MunicipalBuilding,
    MunicipalPremise,
    PrivatizationFamilyMember,
    ServiceCustomer,
    ServiceDeal,
)

_MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
_WEEKDAYS = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)

_ACTIVITY = {
    "privacy_mode.toggle": "включил скрытие персональных данных",
    "invest.sla.refresh": "обновил сроки",
}

_HIGHLIGHT = {
    "uzhv": {"overdue": "queue", "inbox": "appeals", "tasks": "queue", "bpm": "appeals"},
    "invest": {"overdue": "projects", "inbox": "inbox", "tasks": "kanban", "bpm": "inbox"},
    "fuel": {"overdue": "applications", "inbox": "applications", "tasks": "applications"},
    "service": {"overdue": "deals", "inbox": "inbox", "tasks": "queue", "bpm": "inbox"},
    "generic": {"overdue": "cases", "inbox": "inbox", "tasks": "tasks", "bpm": "inbox"},
}


def home_date_label(day) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]}, {_WEEKDAYS[day.weekday()]}"


def _day_phrase(day, today=None) -> str:
    text = f"{day.day} {_MONTHS[day.month - 1]}"
    if today and day.year != today.year:
        text = f"{text} {day.year}"
    return text


def greeting_word(moment) -> str:
    hour = moment.hour
    if 5 <= hour < 12:
        return "Доброе утро"
    if 12 <= hour < 18:
        return "Добрый день"
    if 18 <= hour < 23:
        return "Добрый вечер"
    return "Доброй ночи"


_ROLE_LINKS = {
    "uzhv-cases": "Очередь",
    "uzhv-orphans": "Дети-сироты",
    "uzhv-contracts": "Договоры",
    "uzhv-fund": "Жилфонд",
    "uzhv-inspections": "Проверки",
    "uzhv-appeals": "Обращения",
    "uzhv-reports": "Отчёты",
    "uzhv-resettlement": "Расселение",
    "uzhv-deadlines": "Сроки",
    "uzhv-hub": "Обзор",
    "invest-hub": "Обзор",
    "fuel-operator-hub": "Штаб",
    "service-hub": "Сервис",
    "platform-today": "На сегодня",
    "platform-cases": "Дела",
    "platform-dashboard": "Аналитика",
    "platform-health": "Мониторинг",
    "platform-structure": "Структура",
}


def _is_lead(role) -> bool:
    code = (getattr(role, "code", "") or "").lower()
    return bool(getattr(role, "is_subsystem_admin", False)) or code in {
        "admin",
        "uzhv_admin",
    } or code.endswith("_admin") or code.endswith("_head")


def welcome_role_caption(user, membership) -> str:
    from delayu.models import UserAssignment, UserProfile

    assignment = (
        UserAssignment.objects.filter(
            user=user,
            department__organization__subsystem=membership.subsystem,
        )
        .select_related("position")
        .first()
    )
    if assignment and assignment.position_id and assignment.position.name:
        return assignment.position.name
    profile = UserProfile.objects.filter(user=user).only("position_title").first()
    if profile and (profile.position_title or "").strip():
        return profile.position_title.strip()
    role = getattr(membership, "role", None)
    return (getattr(role, "name", "") or "").strip()


def _scoped(qs, user, scope: str, field: str = "assignee"):
    if scope == "mine":
        return qs.filter(**{field: user})
    return qs


def _closest(qs, field: str, today):
    upcoming = qs.filter(**{f"{field}__gte": today}).order_by(field).first()
    if upcoming:
        return upcoming
    return qs.filter(**{f"{field}__lt": today}).order_by(f"-{field}").first()


def nearest_deadline(subsystem, user, scope: str, today):
    """Ближайший открытый срок: сначала будущий, иначе самый свежий просроченный."""
    from django.urls import reverse

    from delayu.models import CaseFile, TaskItem

    found = []
    case = _closest(
        _scoped(
            CaseFile.objects.filter(subsystem=subsystem, is_archived=False, due_date__isnull=False).exclude(
                status=CaseFile.Status.DONE
            ),
            user,
            scope,
        ).only("id", "number", "due_date"),
        "due_date",
        today,
    )
    if case:
        found.append(
            (
                case.due_date,
                f"дело {case.number}",
                reverse("platform-case-detail", kwargs={"pk": case.pk}),
            )
        )
    task = _closest(
        _scoped(
            TaskItem.objects.filter(
                subsystem=subsystem, completed_at__isnull=True, due_date__isnull=False
            ),
            user,
            scope,
        ).only("id", "title", "due_date"),
        "due_date",
        today,
    )
    if task:
        found.append(
            (
                task.due_date,
                task.title,
                reverse("platform-task-edit", kwargs={"pk": task.pk}),
            )
        )
    if getattr(subsystem, "industry_template", "") == "uzhv":
        from delayu.models import HousingAppeal, HousingContract

        appeal = _closest(
            _scoped(
                HousingAppeal.objects.filter(subsystem=subsystem, due_date__isnull=False).exclude(
                    status__in=[HousingAppeal.Status.ANSWERED, HousingAppeal.Status.CLOSED]
                ),
                user,
                scope,
            ).only("id", "appeal_number", "due_date"),
            "due_date",
            today,
        )
        if appeal:
            found.append(
                (
                    appeal.due_date,
                    f"обращение {appeal.appeal_number}",
                    reverse("uzhv-appeal-edit", kwargs={"pk": appeal.pk}),
                )
            )
        if scope != "mine":
            contract = _closest(
                HousingContract.objects.filter(
                    subsystem=subsystem,
                    application_status=HousingContract.ApplicationStatus.REVIEW,
                    execution_on__isnull=False,
                ).only("id", "contract_number", "execution_on"),
                "execution_on",
                today,
            )
            if contract:
                found.append(
                    (
                        contract.execution_on,
                        f"заявление {contract.contract_number}",
                        reverse("uzhv-contract-edit", kwargs={"pk": contract.pk}),
                    )
                )
    if not found:
        return None
    upcoming = [row for row in found if row[0] >= today]
    due, title, url = (
        min(upcoming, key=lambda row: row[0])
        if upcoming
        else max(found, key=lambda row: row[0])
    )
    when = _day_phrase(due, today)
    return {
        "label": f"Ближайший срок — {title}, {when}",
        "title": title,
        "when": when,
        "url": url,
    }


def remember_card(request) -> None:
    """Запоминает последнюю открытую карточку в сессии этого браузера."""
    path = request.path or ""
    parts = [part for part in path.split("/") if part]
    if request.method != "GET" or not any(part.isdigit() for part in parts):
        return
    if path.startswith(("/static/", "/media/", "/api/", "/admin/")):
        return
    try:
        from django.urls import resolve

        match = resolve(path)
    except Exception:
        return
    name = match.url_name or ""
    if name in {"platform-home"} or name.endswith("-list"):
        return
    label = "карточка"
    for key, title in (
        ("contract", "договор"),
        ("appeal", "обращение"),
        ("case", "дело"),
        ("task", "задача"),
        ("citizen", "житель"),
        ("premise", "помещение"),
    ):
        if key in name:
            label = title
            break
    current = request.session.get("delayu_last_card") or {}
    if current.get("url") == path and current.get("label") == label:
        return
    request.session["delayu_last_card"] = {"url": path, "label": label}


def last_place(subsystem, user, request=None):
    if request is not None:
        saved = request.session.get("delayu_last_card") or {}
        url = saved.get("url") or ""
        if url and url != request.path:
            return {"label": saved.get("label") or "последняя карточка", "url": url}
    from delayu.models import ActivityEvent

    event = (
        ActivityEvent.objects.filter(subsystem=subsystem, actor=user)
        .exclude(link_path="")
        .exclude(verb__startswith="privacy")
        .order_by("-created_at")
        .only("target_repr", "link_path")
        .first()
    )
    if not event or len(event.link_path or "") < 2:
        return None
    label = (event.target_repr or "").strip() or "последняя карточка"
    return {"label": label, "url": event.link_path}


def welcome_links(membership) -> list[dict]:
    from delayu.services.uzhv_roles import department_home

    role = membership.role
    template = getattr(membership.subsystem, "industry_template", "") or ""
    names = []
    if _is_lead(role):
        if template == "uzhv":
            names = ["uzhv-deadlines", "uzhv-reports", "platform-health"]
        elif template == "invest":
            names = ["invest-hub", "platform-dashboard", "platform-health"]
        elif template == "fuel":
            names = ["fuel-operator-hub", "platform-dashboard", "platform-health"]
        elif template == "service":
            names = ["service-hub", "platform-dashboard", "platform-health"]
        else:
            names = ["platform-dashboard", "platform-health", "platform-structure"]
    else:
        home = department_home(getattr(role, "code", "") or "")
        if home:
            names.append(home)
        if template == "uzhv" and "uzhv-deadlines" not in names:
            names.append("uzhv-deadlines")
        if "platform-today" not in names:
            names.append("platform-today")
    links = []
    for name in names[:3]:
        label = _ROLE_LINKS.get(name)
        if label:
            links.append({"url_name": name, "label": label})
    return links


def empty_day_action(membership) -> dict:
    links = welcome_links(membership)
    if links:
        first = links[0]
        return {"url_name": first["url_name"], "label": f"Открыть: {first['label'].lower()}"}
    return {"url_name": "platform-today", "label": "Открыть стол на сегодня"}


def welcome_band(user, membership, scope: str, stats: dict, health: dict, request=None) -> dict:
    from django.utils import timezone

    from delayu.models import CaseFile, TaskItem

    moment = timezone.localtime()
    name = (
        (user.first_name or "").strip()
        or (user.get_full_name() or "").strip()
        or user.get_username()
    )
    overdue = _scoped(
        CaseFile.objects.filter(
            subsystem=membership.subsystem,
            is_archived=False,
            due_date__lt=moment.date(),
        ).exclude(status=CaseFile.Status.DONE),
        user,
        scope,
    ).count()
    if getattr(membership.subsystem, "industry_template", "") == "uzhv":
        from delayu.models import HousingAppeal

        overdue += _scoped(
            HousingAppeal.objects.filter(
                subsystem=membership.subsystem,
                due_date__lt=moment.date(),
            ).exclude(status__in=[HousingAppeal.Status.ANSWERED, HousingAppeal.Status.CLOSED]),
            user,
            scope,
        ).count()
    inbox = stats.get("inbox") or 0
    tasks = _scoped(
        TaskItem.objects.filter(subsystem=membership.subsystem, completed_at__isnull=True),
        user,
        scope,
    ).count()
    if overdue:
        work = f"Просрочено {overdue}. Срок уже прошёл."
        kind = "overdue"
    elif inbox:
        work = f"Входящих {inbox}. Письма ждут разбора."
        kind = "inbox"
    elif tasks:
        work = f"Открытых задач {tasks}."
        kind = "tasks"
    else:
        work = "На сегодня чисто."
        kind = "empty"
    problems = (health or {}).get("problems") or ""
    ok = (health or {}).get("status", "ok") == "ok" and problems in ("", "нет")
    return {
        "greeting": greeting_word(moment),
        "name": name,
        "role": welcome_role_caption(user, membership),
        "work": work,
        "kind": kind,
        "nearest": nearest_deadline(membership.subsystem, user, scope, moment.date()),
        "resume": last_place(membership.subsystem, user, request),
        "links": welcome_links(membership),
        "empty_action": empty_day_action(membership) if kind == "empty" else None,
        "health_ok": ok,
        "health_problems": "" if ok else problems,
    }


def activity_phrase(verb: str) -> str:
    text = (verb or "").strip()
    if text in _ACTIVITY:
        return _ACTIVITY[text]
    if any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in text):
        return text
    return "выполнил действие"


def home_headline(stats, weekly) -> dict:
    overdue = weekly.get("overdue_cases") or 0
    if overdue:
        return {"kind": "overdue", "title": f"{overdue} просроченных", "lead": "Срок уже прошёл."}
    if stats.get("inbox"):
        return {"kind": "inbox", "title": f"{stats['inbox']} входящих", "lead": "Письма ждут разбора."}
    if stats.get("bpm_pending"):
        return {
            "kind": "bpm",
            "title": f"{stats['bpm_pending']} согласований",
            "lead": "Есть согласования.",
        }
    if stats.get("tasks"):
        return {"kind": "tasks", "title": f"{stats['tasks']} открытых задач", "lead": "Есть открытые задачи."}
    return {
        "kind": "empty",
        "title": "Очередь пуста",
        "lead": "Дела и задачи появятся, как только их заведут.",
    }


def fold_activity(events) -> list:
    """Одинаковые подряд события схлопываются в одну строку."""
    folded = []
    for event in events:
        label = getattr(event, "verb_label", "") or ""
        target = event.target_repr or ""
        if folded and folded[-1]["label"] == label and folded[-1]["target"] == target:
            folded[-1]["count"] += 1
            continue
        actor = event.actor
        folded.append(
            {
                "label": label,
                "target": target,
                "when": event.created_at,
                "actor": (actor.get_full_name() or actor.username) if actor else "",
                "count": 1,
            }
        )
    return folded


def home_aside(stats, weekly, kind: str) -> str:
    parts = []
    if kind != "inbox" and stats.get("inbox"):
        parts.append(f"{stats['inbox']} входящих")
    if kind != "bpm" and stats.get("bpm_pending"):
        parts.append(f"{stats['bpm_pending']} согласований")
    if kind != "tasks" and stats.get("tasks"):
        parts.append(f"{stats['tasks']} открытых задач")
    if kind != "overdue" and weekly.get("overdue_cases"):
        parts.append(f"{weekly['overdue_cases']} просроченных")
    if not parts:
        return ""
    if len(parts) == 1:
        return "ещё " + parts[0]
    return "ещё " + ", ".join(parts[:-1]) + " и " + parts[-1]


_SHORT_MONTHS = (
    "янв",
    "фев",
    "мар",
    "апр",
    "май",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)


def _shift_month(year, month, delta):
    month += delta
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return year, month


def _month_series(qs, field):
    rows = (
        qs.annotate(bucket=TruncMonth(field))
        .values("bucket")
        .annotate(cnt=Count("id"))
        .order_by("bucket")
    )
    found = {}
    for row in rows:
        bucket = row["bucket"]
        if bucket is None or not row["cnt"]:
            continue
        found[(bucket.year, bucket.month)] = row["cnt"]
    if not found:
        return [], []
    end = max(found)
    points = [_shift_month(end[0], end[1], -step) for step in range(5, -1, -1)]
    years = {year for year, _month in points}
    labels = []
    series = []
    for year, month in points:
        label = _SHORT_MONTHS[month - 1]
        if len(years) > 1:
            label = f"{label} {str(year)[2:]}"
        labels.append(label)
        series.append(found.get((year, month), 0))
    return labels, series


def _intake_series(qs, field):
    """Годы, если поступления растянуты, иначе месяцы вокруг последних данных."""
    rows = list(
        qs.annotate(bucket=TruncYear(field))
        .values("bucket")
        .annotate(cnt=Count("id"))
        .order_by("bucket")
    )
    years = []
    for row in rows:
        bucket = row["bucket"]
        if bucket is None or not row["cnt"]:
            continue
        years.append((bucket.year, row["cnt"]))
    if len(years) > 2:
        start, end = years[0][0], years[-1][0]
        found = dict(years)
        labels = [str(year) for year in range(start, end + 1)]
        return labels, [found.get(int(label), 0) for label in labels], "по годам"
    labels, series = _month_series(qs, field)
    return labels, series, "последние месяцы"


def home_charts(subsystem, kpi, doors) -> dict:
    """Разные виды сводки: кольцо статусов, линия поступлений, доля закрытых."""
    template = getattr(subsystem, "industry_template", "") or "generic"
    charts = {}
    labels = []
    series = []
    done = 0
    total = 0
    done_caption = ""
    if template == "uzhv":
        rows = list(
            HousingAppeal.objects.filter(subsystem=subsystem)
            .values("status")
            .annotate(cnt=Count("id"))
            .order_by("-cnt")
        )
        names = dict(HousingAppeal.Status.choices)
        labels = [names.get(row["status"], row["status"]) for row in rows]
        series = [row["cnt"] for row in rows]
        total = sum(series)
        done = sum(
            value
            for label, value in zip(labels, series)
            if label in ("Ответ дан", "Закрыто")
        )
        done_caption = "получили ответ или закрыты"
        month_qs = HousingAppeal.objects.filter(subsystem=subsystem)
        month_field = "received_at"
        month_title = "Поступления обращений"
    else:
        pairs = [
            ("Входящие", kpi.get("corr_in_work") or 0),
            ("Дела", kpi.get("cases_in_progress") or 0),
            ("Задачи", kpi.get("tasks_open") or 0),
            ("Согласования", kpi.get("bpm_pending") or 0),
            ("Просрочено", kpi.get("cases_overdue") or 0),
        ]
        pairs = [pair for pair in pairs if pair[1]]
        if not pairs:
            pairs = [(door["title"], door["count"]) for door in doors if door["count"]]
        labels = [title for title, _count in pairs]
        series = [count for _title, count in pairs]
        total = kpi.get("cases_total") or 0
        done = kpi.get("cases_done") or 0
        done_caption = "дел исполнено"
        month_qs = Correspondence.objects.filter(
            subsystem=subsystem, direction=Correspondence.Direction.IN
        )
        month_field = "reg_date"
        month_title = "Входящие по месяцам"
    slice_total = sum(series)
    if labels and slice_total:
        charts["donut"] = {
            "title": "Обращения по статусам" if template == "uzhv" else "Состав работы",
            "subtitle": f"{slice_total} всего",
            "labels": labels,
            "series": series,
        }
    month_labels, month_series, month_subtitle = _intake_series(month_qs, month_field)
    if any(month_series):
        charts["area"] = {
            "title": month_title,
            "subtitle": month_subtitle,
            "labels": month_labels,
            "series": month_series,
        }
    if template == "uzhv" and total:
        charts["radial"] = {
            "value": round(done * 100 / total),
            "label": "Доля закрытых",
            "caption": f"{done} из {total} {done_caption}",
        }
    elif total:
        charts["radial"] = {
            "value": round(done * 100 / total),
            "label": "Доля закрытых",
            "caption": f"{done} из {total} {done_caption}",
        }
    if template == "uzhv":
        charts.update(_uzhv_atlas(subsystem))
    return charts


def _labeled(rows, names, field):
    labels = []
    series = []
    for row in rows:
        if not row["cnt"]:
            continue
        code = row[field] or ""
        labels.append(names.get(code, code or "Не указано"))
        series.append(row["cnt"])
    return labels, series


def _shares(pairs):
    total = sum(count for _title, count, _tone in pairs) or 1
    rows = []
    for title, count, tone in pairs:
        rows.append(
            {
                "title": title,
                "count": count,
                "share": round(count * 100 / total),
                "tone": tone,
            }
        )
    return rows


def _uzhv_atlas(subsystem) -> dict:
    """Живые реестры УЖВ: карточки, доли и ряды для разных видов графиков."""
    buildings = MunicipalBuilding.objects.filter(subsystem=subsystem)
    premises = MunicipalPremise.objects.filter(building__subsystem=subsystem)
    contracts = HousingContract.objects.filter(subsystem=subsystem)
    visits = HousingContractVisit.objects.filter(subsystem=subsystem)

    condition_labels, condition_series = _labeled(
        buildings.values("condition").annotate(cnt=Count("id")),
        dict(MunicipalBuilding.Condition.choices),
        "condition",
    )
    building_total = sum(condition_series)
    premise_labels, premise_series = _labeled(
        premises.values("status").annotate(cnt=Count("id")),
        dict(MunicipalPremise.Status.choices),
        "status",
    )
    contract_labels, contract_series = _labeled(
        contracts.values("contract_type").annotate(cnt=Count("id")).order_by("-cnt"),
        dict(HousingContract.ContractType.choices),
        "contract_type",
    )
    visit_labels, visit_series = _labeled(
        visits.values("kind").annotate(cnt=Count("id")).order_by("-cnt"),
        dict(HousingContractVisit.Kind.choices),
        "kind",
    )
    conclusion_labels, conclusion_series = _labeled(
        HousingAppeal.objects.filter(subsystem=subsystem)
        .exclude(conclusion_kind="")
        .values("conclusion_kind")
        .annotate(cnt=Count("id"))
        .order_by("-cnt"),
        dict(HousingAppeal.ConclusionKind.choices),
        "conclusion_kind",
    )
    years = Counter(
        (year // 10) * 10
        for year in buildings.exclude(year_built__isnull=True).values_list("year_built", flat=True)
        if year
    )
    decade_labels = [f"{year}-е" for year in sorted(years)]
    decade_series = [years[year] for year in sorted(years)]
    known_years = sum(decade_series)

    citizens = HousingCitizen.objects.filter(subsystem=subsystem).count()
    accounts = HousingPersonalAccount.objects.filter(subsystem=subsystem).count()
    family = PrivatizationFamilyMember.objects.filter(subsystem=subsystem).count()
    unfit = premises.filter(unfit_for_living=True).count()
    resettle = buildings.filter(in_resettlement_program=True).count()
    active = contracts.filter(is_active=True).count()
    contract_total = sum(contract_series)
    premise_total = sum(premise_series)
    visit_total = sum(visit_series)

    facts = [
        ("Жители", citizens, "uzhv-citizens", "ri-user-3-line", "primary"),
        ("Помещения", premise_total, "uzhv-fund", "ri-home-4-line", "info"),
        ("Лицевые счета", accounts, "uzhv-personal-accounts", "ri-bank-card-line", "success"),
        ("Договоры", contract_total, "uzhv-contracts", "ri-file-paper-2-line", "warning"),
        ("Обращения за договором", visit_total, "uzhv-contract-visits", "ri-chat-1-line", "primary"),
        ("Семья приватизации", family, "uzhv-contracts", "ri-group-line", "info"),
        ("Непригодные", unfit, "uzhv-unfit-premises", "ri-error-warning-line", "danger"),
        ("Расселение", resettle, "uzhv-resettlement", "ri-truck-line", "warning"),
    ]
    atlas = {
        "facts": [
            {"title": title, "count": count, "url_name": url_name, "icon": icon, "tone": tone}
            for title, count, url_name, icon, tone in facts
            if count
        ]
    }
    meters = []
    if building_total and condition_labels:
        tones = {"Исправный": "success", "Аварийный": "danger", "На расселении": "warning"}
        meters.append(
            {
                "title": "Дома",
                "rows": _shares(
                    [
                        (label, count, tones.get(label, "primary"))
                        for label, count in zip(condition_labels, condition_series)
                    ]
                ),
            }
        )
    if premise_total and premise_labels:
        tones = {"Занято": "primary", "Свободно": "success", "Резерв": "warning"}
        meters.append(
            {
                "title": "Помещения",
                "rows": _shares(
                    [
                        (label, count, tones.get(label, "info"))
                        for label, count in zip(premise_labels, premise_series)
                    ]
                ),
            }
        )
    if meters:
        atlas["meters"] = meters
    if contract_series:
        atlas["contract_bars"] = {
            "title": "Договоры по видам",
            "subtitle": f"{contract_total} всего",
            "labels": contract_labels,
            "series": contract_series,
        }
    if visit_series:
        atlas["visit_columns"] = {
            "title": "Обращения за договором",
            "subtitle": f"{visit_total} записей",
            "labels": visit_labels,
            "series": visit_series,
        }
    if conclusion_series:
        atlas["conclusion_donut"] = {
            "title": "Заключения по обращениям",
            "subtitle": f"{sum(conclusion_series)} всего",
            "labels": conclusion_labels,
            "series": conclusion_series,
        }
    if contract_total:
        atlas["active_radial"] = {
            "value": round(active * 100 / contract_total),
            "label": "Действующие договоры",
            "caption": f"{active} из {contract_total} ещё действуют",
        }
    if decade_series:
        atlas["decade_columns"] = {
            "title": "Год постройки",
            "subtitle": f"указан у {known_years} из {building_total} домов",
            "labels": decade_labels,
            "series": decade_series,
        }
    return atlas


def _count(model, subsystem) -> int:
    return model.objects.filter(subsystem=subsystem).count()


def home_doors(subsystem, stats, kind: str) -> list:
    template = getattr(subsystem, "industry_template", None) or "generic"
    spec = {
        "uzhv": [
            ("queue", "Очередь", "uzhv-cases", _count(HousingQueueCase, subsystem), "ri-list-check-2", "warning"),
            ("appeals", "Обращения", "uzhv-appeals", _count(HousingAppeal, subsystem), "ri-chat-1-line", "info"),
            ("inspections", "Проверки", "uzhv-inspections", _count(HousingInspection, subsystem), "ri-search-eye-line", "success"),
            ("fund", "Жилфонд", "uzhv-fund", _count(MunicipalBuilding, subsystem), "ri-building-2-line", "primary"),
        ],
        "invest": [
            ("projects", "Проекты", "invest-projects", _count(InvestProject, subsystem), "ri-building-line", "primary"),
            ("inbox", "Входящие", "invest-inbox", stats.get("inbox") or 0, "ri-mail-line", "info"),
            ("kanban", "Доска", "invest-kanban", 0, "ri-kanban-view", "warning"),
            ("investors", "Инвесторы", "invest-investors", _count(InvestInvestor, subsystem), "ri-user-star-line", "success"),
        ],
        "fuel": [
            ("applications", "Заявки", "fuel-operator-applications", _count(FuelApplication, subsystem), "ri-file-list-3-line", "primary"),
            ("azs", "АЗС", "fuel-operator-azs", _count(FuelAzsStation, subsystem), "ri-gas-station-line", "warning"),
            ("summary", "Сводка", "fuel-operator-dashboard", 0, "ri-dashboard-line", "info"),
            ("hub", "Штаб", "fuel-operator-hub", 0, "ri-community-line", "success"),
        ],
        "service": [
            ("customers", "Клиенты", "service-customers", _count(ServiceCustomer, subsystem), "ri-user-3-line", "primary"),
            ("deals", "Сделки", "service-deals", _count(ServiceDeal, subsystem), "ri-handshake-line", "success"),
            ("inbox", "Входящие", "service-inbox", stats.get("inbox") or 0, "ri-mail-line", "info"),
            ("queue", "Очередь", "service-queue", stats.get("tasks") or 0, "ri-list-check-2", "warning"),
        ],
    }.get(
        template,
        [
            ("cases", "Дела", "platform-cases", stats.get("cases") or 0, "ri-folder-line", "primary"),
            ("documents", "Документы", "platform-documents", stats.get("documents") or 0, "ri-file-text-line", "info"),
            ("inbox", "Входящие", "platform-inbox", stats.get("inbox") or 0, "ri-mail-line", "warning"),
            ("tasks", "Задачи", "platform-today", stats.get("tasks") or 0, "ri-calendar-check-line", "success"),
        ],
    )
    current = _HIGHLIGHT.get(template, _HIGHLIGHT["generic"]).get(kind, "")
    return [
        {
            "key": key,
            "title": title,
            "url_name": url_name,
            "count": count,
            "current": key == current,
            "icon": icon,
            "tone": tone,
        }
        for key, title, url_name, count, icon, tone in spec
    ]

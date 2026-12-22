"""Демонстрационный обмен УЖВ с БТИ, ДГХ, АИС УМИ и СМЭВ.

Живые каналы ведомств не вызываются. Записи нужны, чтобы показать
сотруднику ход запроса, загрузки и ответа до согласия ведомств.
Карточки жилфонда и судебный журнал эта демонстрация не меняет.
"""

from __future__ import annotations

import json
from io import BytesIO

from django.db import connection
from django.utils import timezone

TABLE = "delayu_uzhv_exchange_demo"
_READY = False

CHANNELS = {
    "bti": "БТИ",
    "dgh": "ДГХ",
    "umi": "АИС УМИ",
    "smev": "СМЭВ",
}

DGH_HEADERS = (
    "Адрес",
    "Кадастровый номер",
    "Номер решения",
    "Дата решения",
    "Заключение",
)

DGH_SAMPLE_ROWS = (
    (
        "г. Краснодар, ул. Демонстрационная, д. 1",
        "23:43:0000000:1001",
        "ДГХ-ДЕМО-1",
        "12.03.2026",
        "Признать аварийным",
    ),
    (
        "г. Краснодар, ул. Демонстрационная, д. 2",
        "23:43:0000000:1002",
        "ДГХ-ДЕМО-2",
        "12.03.2026",
        "Признать аварийным",
    ),
)


def ensure_exchange_demo_storage() -> None:
    global _READY
    if _READY:
        return
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                id serial PRIMARY KEY,
                subsystem_id integer NOT NULL,
                channel varchar(16) NOT NULL,
                kind varchar(32) NOT NULL,
                title varchar(255) NOT NULL,
                status varchar(64) NOT NULL,
                payload text NOT NULL DEFAULT '{{}}',
                created_at timestamptz NOT NULL DEFAULT now(),
                created_by_id integer NULL
            )
            """
        )
    _READY = True


def _add(subsystem, user, channel, kind, title, status, payload) -> int:
    ensure_exchange_demo_storage()
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            INSERT INTO {TABLE}
                (subsystem_id, channel, kind, title, status, payload, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            [
                subsystem.pk,
                channel,
                kind,
                title[:255],
                status[:64],
                json.dumps(payload, ensure_ascii=False),
                getattr(user, "pk", None),
            ],
        )
        return cursor.fetchone()[0]


def list_records(subsystem, channel: str | None = None) -> list[dict]:
    ensure_exchange_demo_storage()
    sql = f"""
        SELECT id, channel, kind, title, status, payload, created_at
        FROM {TABLE}
        WHERE subsystem_id = %s
    """
    params = [subsystem.pk]
    if channel:
        sql += " AND channel = %s"
        params.append(channel)
    sql += " ORDER BY id DESC LIMIT 40"
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    records = []
    for pk, channel_code, kind, title, status, payload, created_at in rows:
        try:
            data = json.loads(payload or "{}")
        except json.JSONDecodeError:
            data = {}
        records.append(
            {
                "id": pk,
                "channel": channel_code,
                "channel_label": CHANNELS.get(channel_code, channel_code),
                "kind": kind,
                "title": title,
                "status": status,
                "payload": data,
                "created_at": created_at,
            }
        )
    return records


def _smev_pair(subsystem, user, title, request_text, response_text, source) -> None:
    _add(
        subsystem,
        user,
        "smev",
        "smev",
        title,
        "Ответ получен",
        {
            "note": "Учебный контур СМЭВ. В федеральную шину запрос не уходил.",
            "source": source,
            "request": request_text,
            "response": response_text,
        },
    )


OBJECT_KINDS = {
    "building": "Дом",
    "premise": "Помещение",
    "citizen": "Гражданин",
    "case": "Учётное дело",
    "court": "Судебное дело",
}

TAB_OBJECTS = {
    "bti": ("building", "premise"),
    "dgh": ("building",),
    "umi": ("building", "premise", "citizen", "court"),
    "smev": ("building", "premise", "citizen", "case", "court"),
}


def search_objects(subsystem, kind: str, query: str) -> list[dict]:
    from django.db.models import Q

    from delayu.models_uzhv import (
        HousingCitizen,
        HousingCourtCase,
        HousingQueueCase,
        MunicipalBuilding,
        MunicipalPremise,
    )
    from delayu.uzhv.lookup import premise_q

    query = " ".join((query or "").split())
    if len(query) < 2 or kind not in OBJECT_KINDS:
        return []
    tokens = query.split()[:4]
    if kind == "building":
        qs = MunicipalBuilding.objects.filter(subsystem=subsystem)
        for token in tokens:
            qs = qs.filter(address__icontains=token)
        return [{"id": row.pk, "text": row.address} for row in qs.order_by("address", "pk")[:20]]
    if kind == "premise":
        qs = MunicipalPremise.objects.filter(building__subsystem=subsystem).select_related("building")
        qs = qs.filter(premise_q(query))
        return [
            {"id": row.pk, "text": f"{row.building.address}, пом. {row.number}"}
            for row in qs.order_by("building__address", "number", "pk")[:20]
        ]
    if kind == "citizen":
        qs = HousingCitizen.objects.filter(subsystem=subsystem)
        for token in tokens:
            qs = qs.filter(
                Q(last_name__icontains=token)
                | Q(first_name__icontains=token)
                | Q(middle_name__icontains=token)
            )
        return [
            {"id": row.pk, "text": row.full_name}
            for row in qs.order_by("last_name", "first_name", "pk")[:20]
        ]
    if kind == "case":
        qs = HousingQueueCase.objects.filter(subsystem=subsystem).select_related("citizen")
        for token in tokens:
            qs = qs.filter(
                Q(case_number__icontains=token)
                | Q(citizen__last_name__icontains=token)
                | Q(citizen__first_name__icontains=token)
            )
        rows = []
        for row in qs.order_by("-pk")[:20]:
            label = row.case_number
            if row.citizen_id:
                label = f"{label} · {row.citizen.full_name}"
            rows.append({"id": row.pk, "text": label})
        return rows
    qs = HousingCourtCase.objects.filter(subsystem=subsystem)
    for token in tokens:
        qs = qs.filter(
            Q(case_number__icontains=token)
            | Q(check_address__icontains=token)
            | Q(court_name__icontains=token)
        )
    return [
        {
            "id": row.pk,
            "text": f"{row.case_number} · {row.check_address or row.court_name}",
        }
        for row in qs.order_by("-pk")[:20]
    ]


def resolve_object(subsystem, kind: str, object_id) -> dict:
    from delayu.models_uzhv import (
        HousingCitizen,
        HousingCourtCase,
        HousingQueueCase,
        MunicipalBuilding,
        MunicipalPremise,
    )

    try:
        pk = int(object_id)
    except (TypeError, ValueError):
        raise ValueError("Выберите объект из реестра.")
    if kind == "building":
        row = MunicipalBuilding.objects.filter(subsystem=subsystem, pk=pk).first()
        if not row:
            raise ValueError("Дом не найден.")
        return {
            "kind": kind,
            "kind_label": OBJECT_KINDS[kind],
            "id": row.pk,
            "label": row.address,
            "address": row.address,
            "cadastral": row.cadastral_number or "",
            "premise_number": "",
        }
    if kind == "premise":
        row = (
            MunicipalPremise.objects.filter(building__subsystem=subsystem, pk=pk)
            .select_related("building")
            .first()
        )
        if not row:
            raise ValueError("Помещение не найдено.")
        return {
            "kind": kind,
            "kind_label": OBJECT_KINDS[kind],
            "id": row.pk,
            "label": f"{row.building.address}, пом. {row.number}",
            "address": row.building.address,
            "cadastral": row.building.cadastral_number or "",
            "premise_number": row.number,
        }
    if kind == "citizen":
        row = HousingCitizen.objects.filter(subsystem=subsystem, pk=pk).first()
        if not row:
            raise ValueError("Гражданин не найден.")
        return {
            "kind": kind,
            "kind_label": OBJECT_KINDS[kind],
            "id": row.pk,
            "label": row.full_name,
            "address": row.reg_address or "",
            "cadastral": "",
            "premise_number": "",
        }
    if kind == "case":
        row = (
            HousingQueueCase.objects.filter(subsystem=subsystem, pk=pk)
            .select_related("citizen")
            .first()
        )
        if not row:
            raise ValueError("Учётное дело не найдено.")
        label = row.case_number
        if row.citizen_id:
            label = f"{label} · {row.citizen.full_name}"
        return {
            "kind": kind,
            "kind_label": OBJECT_KINDS[kind],
            "id": row.pk,
            "label": label,
            "address": "",
            "cadastral": "",
            "premise_number": "",
        }
    if kind == "court":
        row = HousingCourtCase.objects.filter(subsystem=subsystem, pk=pk).first()
        if not row:
            raise ValueError("Судебное дело не найдено.")
        return {
            "kind": kind,
            "kind_label": OBJECT_KINDS[kind],
            "id": row.pk,
            "label": f"{row.case_number} · {row.check_address or row.court_name}",
            "address": row.check_address or "",
            "cadastral": "",
            "premise_number": "",
        }
    raise ValueError("Выберите вид объекта.")


def form_exchange_request(subsystem, tab: str, kind: str, object_id, info_kind: str = "") -> dict:
    allowed = TAB_OBJECTS.get(tab) or ()
    if kind not in allowed:
        raise ValueError("Для этого обмена выберите подходящий объект.")
    obj = resolve_object(subsystem, kind, object_id)
    cadastral = obj["cadastral"] or "не указан"
    address = obj["address"] or obj["label"]
    premise = f", помещение {obj['premise_number']}" if obj["premise_number"] else ""
    if tab == "bti":
        recipient = "Краснодарское БТИ"
        subject = f"Сведения технического учёта: {obj['label']}"
        body = (
            f"Прошу предоставить сведения технического учёта по объекту: {address}{premise}. "
            f"Кадастровый номер: {cadastral}."
        )
    elif tab == "dgh":
        recipient = "ДГХ, комиссия по признанию аварийности"
        subject = f"Решение об аварийности: {obj['label']}"
        body = (
            f"Прошу сообщить, имеется ли решение комиссии о признании дома аварийным: {address}. "
            f"Кадастровый номер: {cadastral}."
        )
    elif tab == "umi":
        recipient = "АИС УМИ"
        subject = f"Судебные иски по объекту: {obj['label']}"
        body = f"Прошу предоставить сведения о судебных исках, связанных с объектом: {obj['label']}."
    else:
        kind_label = (info_kind or "").strip() or "Сведения БТИ"
        recipient = "СМЭВ"
        subject = f"{kind_label}: {obj['label']}"
        body = f"Вид сведений: {kind_label}. Объект запроса: {obj['label']}."
        if obj["address"]:
            body += f" Адрес: {obj['address']}."
        if obj["cadastral"]:
            body += f" Кадастровый номер: {obj['cadastral']}."
    return {
        "tab": tab,
        "recipient": recipient,
        "subject": subject,
        "body": body,
        "info_kind": (info_kind or "").strip(),
        "object": obj,
    }


def send_bti(subsystem, user, draft: dict) -> dict:
    obj = draft["object"]
    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    answer = {
        "note": "",
        "recipient": draft["recipient"],
        "subject": draft["subject"],
        "body": draft["body"],
        "object_label": obj["label"],
        "object_kind": obj["kind_label"],
        "address": obj["address"] or obj["label"],
        "cadastral": obj["cadastral"] or "не указан",
        "passport": f"БТИ-ДЕМО-{stamp}",
        "total_area": "54,20",
        "living_area": "32,10",
        "wear": "28",
        "year_built": "1974",
    }
    _add(
        subsystem,
        user,
        "bti",
        "bti",
        draft["subject"],
        "Ответ получен",
        answer,
    )
    _smev_pair(
        subsystem,
        user,
        "СМЭВ: сведения БТИ",
        draft["body"],
        f"Паспорт {answer['passport']}. Площадь {answer['total_area']} м², износ {answer['wear']}%.",
        "bti",
    )
    return answer


def send_dgh_request(subsystem, user, draft: dict) -> dict:
    obj = draft["object"]
    answer = {
        "note": "",
        "recipient": draft["recipient"],
        "subject": draft["subject"],
        "body": draft["body"],
        "object_label": obj["label"],
        "object_kind": obj["kind_label"],
        "address": obj["address"] or obj["label"],
        "cadastral": obj["cadastral"] or "не указан",
        "decision": "В учебном контуре решение комиссии не поступало",
    }
    _add(
        subsystem,
        user,
        "dgh",
        "dgh-request",
        draft["subject"],
        "Ответ получен",
        answer,
    )
    return answer


def sample_dgh_workbook() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Решения комиссии"
    sheet.append(list(DGH_HEADERS))
    for row in DGH_SAMPLE_ROWS:
        sheet.append(list(row))
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _cell(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%d.%m.%Y")
    return str(value).strip()


def _match_building(subsystem, address: str, cadastral: str):
    from delayu.models_uzhv import MunicipalBuilding

    qs = MunicipalBuilding.objects.filter(subsystem=subsystem)
    if cadastral:
        found = qs.filter(cadastral_number=cadastral).first()
        if found:
            return found
    if address:
        found = qs.filter(address__iexact=address).first()
        if found:
            return found
    return None


def import_dgh(subsystem, user, uploaded) -> dict:
    from openpyxl import load_workbook

    if uploaded is None:
        raise ValueError("Выберите файл Excel.")
    name = getattr(uploaded, "name", "") or ""
    if not name.lower().endswith(".xlsx"):
        raise ValueError("Нужен файл Excel в формате xlsx.")
    book = load_workbook(uploaded, read_only=True, data_only=True)
    sheet = book.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        raise ValueError("В файле нет строк.")
    header = [_cell(value) for value in rows[0]]
    if header[:5] != list(DGH_HEADERS):
        raise ValueError(
            "Первая строка должна быть: Адрес, Кадастровый номер, Номер решения, Дата решения, Заключение."
        )
    parsed = []
    for raw in rows[1:]:
        values = [_cell(value) for value in (raw or ())[:5]]
        while len(values) < 5:
            values.append("")
        if not any(values):
            continue
        address, cadastral, decision, decided_on, conclusion = values
        building = _match_building(subsystem, address, cadastral)
        parsed.append(
            {
                "address": address,
                "cadastral": cadastral,
                "decision": decision,
                "decided_on": decided_on,
                "conclusion": conclusion,
                "matched": bool(building),
                "fund_address": building.address if building else "",
                "fund_state": building.get_condition_display() if building else "",
            }
        )
    if not parsed:
        raise ValueError("В файле нет решений комиссии.")
    matched = sum(1 for row in parsed if row["matched"])
    result = {
        "note": "Демонстрационная загрузка. Карточки жилфонда не изменялись.",
        "filename": name,
        "rows": parsed,
        "matched": matched,
        "total": len(parsed),
    }
    _add(
        subsystem,
        user,
        "dgh",
        "dgh",
        f"Список ДГХ: {name}",
        f"Загружено решений: {len(parsed)}",
        result,
    )
    return result


def pull_umi(subsystem, user, draft: dict) -> list[dict]:
    obj = draft["object"]
    cases = [
        {
            "case_number": "УМИ-ДЕМО-1",
            "court_name": "Суд, демонстрационный контур",
            "subject": f"Иск, связанный с объектом запроса",
            "status": "В производстве",
            "hearing": "15.01.2027",
        },
        {
            "case_number": "УМИ-ДЕМО-2",
            "court_name": "Суд, демонстрационный контур",
            "subject": "Иск о предоставлении жилого помещения",
            "status": "Назначено заседание",
            "hearing": "22.01.2027",
        },
    ]
    _add(
        subsystem,
        user,
        "umi",
        "umi",
        draft["subject"],
        "Получено дел: 2, демонстрация",
        {
            "note": "",
            "recipient": draft["recipient"],
            "subject": draft["subject"],
            "body": draft["body"],
            "object_label": obj["label"],
            "object_kind": obj["kind_label"],
            "cases": cases,
        },
    )
    return cases


def send_smev(subsystem, user, draft: dict) -> dict:
    stamp = timezone.now().strftime("%d.%m.%Y %H:%M")
    payload = {
        "note": "Учебный контур СМЭВ. В федеральную шину запрос не уходил.",
        "source": "smev",
        "recipient": draft["recipient"],
        "subject": draft["subject"],
        "body": draft["body"],
        "object_label": draft["object"]["label"],
        "object_kind": draft["object"]["kind_label"],
        "request": draft["body"],
        "response": f"Учебный ответ получен {stamp}.",
    }
    _add(
        subsystem,
        user,
        "smev",
        "smev",
        draft["subject"],
        "Ответ получен",
        payload,
    )
    return payload

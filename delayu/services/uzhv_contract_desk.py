"""Стол договоров: сроки, состав, история, напоминания и годовой реестр."""
from __future__ import annotations

from datetime import date, timedelta

from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from delayu.models_uzhv import (
    HousingContract,
    HousingContractAttachment,
    HousingContractEvent,
    MunicipalPremise,
    PrivatizationFamilyMember,
)

_READY = False
TRACKED = (
    ("application_status", "Статус"),
    ("basis", "Основание"),
    ("basis_details", "Реквизиты основания"),
    ("mfc_number", "Номер МФЦ"),
    ("incoming_number", "Входящий номер"),
    ("refusal_reason", "Причина отказа"),
    ("executor_id", "Исполнитель"),
    ("contract_requisites", "Реквизиты договора"),
)


def ensure_contract_desk_storage() -> None:
    global _READY
    if _READY:
        return
    from django.db import connection

    table = HousingContract._meta.db_table
    with connection.cursor() as cursor:
        columns = {col.name for col in connection.introspection.get_table_description(cursor, table)}
        if "executor_id" not in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN executor_id integer NULL "
                "REFERENCES auth_user(id) ON DELETE SET NULL"
            )
        if "refusal_reason" not in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN refusal_reason text NOT NULL DEFAULT ''"
            )
        else:
            cursor.execute(
                """
                SELECT data_type
                FROM information_schema.columns
                WHERE table_name = %s AND column_name = 'refusal_reason'
                """,
                [table],
            )
            kind = cursor.fetchone()
            if kind and kind[0] and kind[0] != "text":
                cursor.execute(f"ALTER TABLE {table} ALTER COLUMN refusal_reason TYPE text")
        if "service_position" not in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN service_position varchar(255) NOT NULL DEFAULT ''"
            )
        if "mfc_office_code" not in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN mfc_office_code varchar(16) NOT NULL DEFAULT ''"
            )
        if "result_comment" not in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN result_comment text NOT NULL DEFAULT ''"
            )
        if "archive_place" not in columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN archive_place varchar(64) NOT NULL DEFAULT ''"
            )
        if "issued_on" not in columns:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN issued_on date NULL")
        if "assigned_on" not in columns:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN assigned_on date NULL")
        if "type_seq" not in columns:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN type_seq integer NULL")
    event_table = HousingContractEvent._meta.db_table
    if event_table not in set(connection.introspection.table_names()):
        with connection.schema_editor() as editor:
            editor.create_model(HousingContractEvent)
    _READY = True
    _fill_named_statuses()


def _fill_named_statuses() -> None:
    """Пустой статус заполняется только там, где в примечании уже написан результат."""
    from delayu.services.uzhv_contract_process import status_from_notes

    named = {
        HousingContract.ApplicationStatus.RETURNED,
        HousingContract.ApplicationStatus.ANSWERED,
    }
    qs = HousingContract.objects.filter(
        contract_type=HousingContract.ContractType.PRIVATIZATION,
        application_status="",
    ).filter(Q(notes__icontains="Возврат документов") | Q(notes__icontains="Направлен ответ"))
    for contract in qs.iterator(chunk_size=100):
        status = status_from_notes(contract.notes, contract.contract_number)
        if status in named:
            contract.application_status = status
            contract.save(update_fields=["application_status"])


def role_code(user) -> str:
    if user is None or not getattr(user, "is_authenticated", False):
        return ""
    from delayu.menu import get_active_membership

    membership = get_active_membership(user)
    if membership is None or membership.role_id is None:
        return ""
    return (membership.role.code or "").lower()


def sees_all_contracts(user) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    code = role_code(user)
    return code in {"admin", "uzhv_admin"} or code.endswith("_admin") or _role_flag(user, "is_subsystem_admin")


def _role_flag(user, name: str) -> bool:
    from delayu.menu import get_active_membership

    membership = get_active_membership(user)
    return bool(membership and membership.role_id and getattr(membership.role, name, False))


def is_contract_head(user) -> bool:
    code = role_code(user)
    return code in {"uzhv_head", "uzhv_deputy", "uzhv_manager"} or code.endswith("_head")


def department_user_ids(user, subsystem) -> set[int]:
    from delayu.models import UserAssignment

    departments = UserAssignment.objects.filter(
        user=user, department__organization__subsystem=subsystem
    ).values_list("department_id", flat=True)
    if not departments:
        return {user.pk}
    return set(
        UserAssignment.objects.filter(department_id__in=list(departments)).values_list(
            "user_id", flat=True
        )
    )


def visible_executor_ids(user, subsystem) -> set[int]:
    from delayu.services.delegation import delegation_principals

    ids = {user.pk, *delegation_principals(user, subsystem)}
    if is_contract_head(user):
        ids.update(department_user_ids(user, subsystem))
    return ids


def scope_contract_queryset(qs, user, subsystem):
    """Специалист видит свои заявления и нераспределённые. Руководитель — подразделение."""
    if sees_all_contracts(user) or not getattr(user, "is_authenticated", False):
        return qs
    code = role_code(user)
    if code != "uzhv_contract_spec" and not is_contract_head(user):
        return qs
    ids = visible_executor_ids(user, subsystem)
    own = Q(executor_id__in=ids) | Q(executor__isnull=True)
    return qs.filter(~Q(contract_type=HousingContract.ContractType.PRIVATIZATION) | own)


def annotate_contract_files(qs):
    pdf = HousingContractAttachment.objects.filter(contract_id=OuterRef("pk"), file__iendswith=".pdf")
    return qs.annotate(has_pdf=Exists(pdf))


def apply_contract_filters(qs, params, today: date | None = None):
    today = today or timezone.now().date()
    status = (params.get("status") or "").strip()
    tone = (params.get("tone") or "").strip()
    if status in dict(HousingContract.ApplicationStatus.choices):
        qs = qs.filter(application_status=status)
    if tone == "danger":
        qs = qs.filter(application_status=HousingContract.ApplicationStatus.REVIEW, execution_on__lte=today)
    elif tone == "warning":
        qs = qs.filter(
            application_status=HousingContract.ApplicationStatus.REVIEW,
            execution_on__gt=today,
            execution_on__lte=today + timedelta(days=7),
        )
    if params.get("received_from"):
        qs = qs.filter(received_on__gte=params["received_from"])
    if params.get("received_to"):
        qs = qs.filter(received_on__lte=params["received_to"])
    if params.get("execution_from"):
        qs = qs.filter(execution_on__gte=params["execution_from"])
    if params.get("execution_to"):
        qs = qs.filter(execution_on__lte=params["execution_to"])
    if params.get("incomplete") == "1":
        qs = qs.filter(application_status=HousingContract.ApplicationStatus.CONTRACT).filter(
            Q(contract_requisites="") | Q(has_pdf=False)
        )
    return qs


def tone_counts(qs, today: date | None = None) -> dict:
    today = today or timezone.now().date()
    review = qs.filter(application_status=HousingContract.ApplicationStatus.REVIEW)
    return {
        "danger": review.filter(execution_on__lte=today).count(),
        "warning": review.filter(execution_on__gt=today, execution_on__lte=today + timedelta(days=7)).count(),
        "special": qs.filter(contract_type=HousingContract.ContractType.SPECIAL).count(),
        "incomplete": qs.filter(application_status=HousingContract.ApplicationStatus.CONTRACT)
        .filter(Q(contract_requisites="") | Q(has_pdf=False))
        .count(),
    }


def missing_contract_numbers(subsystem, year: int | None = None, limit: int = 20) -> list[int]:
    year = year or timezone.now().year
    suffix = f"/{year}"
    present = set()
    numbers = HousingContract.objects.filter(
        subsystem=subsystem, contract_number__endswith=suffix
    ).values_list("contract_number", flat=True)
    for raw in numbers.iterator(chunk_size=500):
        head, _, tail = (raw or "").rpartition("/")
        if tail == str(year) and head.isdigit():
            present.add(int(head))
    if len(present) < 2:
        return []
    start, stop = min(present), max(present)
    gaps = [number for number in range(start, stop + 1) if number not in present]
    return gaps[:limit]


def premise_chain(contract) -> list:
    if not contract.premise_id:
        return []
    rows = list(
        HousingContract.objects.filter(
            premise_id=contract.premise_id,
            contract_type__in=[
                HousingContract.ContractType.ORPHAN,
                HousingContract.ContractType.SOCIAL,
                HousingContract.ContractType.PRIVATIZATION,
            ],
        )
        .exclude(notes__startswith="dogovor1:")
        .order_by("signed_at", "id")
    )
    order = {
        HousingContract.ContractType.ORPHAN: 0,
        HousingContract.ContractType.SOCIAL: 1,
        HousingContract.ContractType.PRIVATIZATION: 2,
    }
    rows.sort(key=lambda row: (order.get(row.contract_type, 9), row.signed_at, row.pk))
    return rows


def premise_contracts(premise) -> list:
    return list(
        HousingContract.objects.filter(premise=premise)
        .select_related("citizen")
        .order_by("signed_at", "id")
    )


def record_contract_event(contract, user, summary: str) -> None:
    text = " ".join((summary or "").split())[:500]
    if not text:
        return
    HousingContractEvent.objects.create(contract=contract, user=user if getattr(user, "is_authenticated", False) else None, summary=text)


def snapshot_contract(contract) -> dict:
    return {name: getattr(contract, name, None) for name, _label in TRACKED}


def record_contract_changes(contract, before: dict, user) -> None:
    labels = dict(TRACKED)
    parts = []
    for name, label in labels.items():
        old = before.get(name)
        new = getattr(contract, name, None)
        if old == new:
            continue
        if name == "application_status":
            choices = dict(HousingContract.ApplicationStatus.choices)
            old = choices.get(old, old or "—")
            new = choices.get(new, new or "—")
        elif name == "basis":
            choices = dict(HousingContract.BasisKind.choices)
            old = choices.get(old, old or "—")
            new = choices.get(new, new or "—")
        elif name == "executor_id":
            old = old or "—"
            new = new or "—"
        parts.append(f"{label}: {old or '—'} → {new or '—'}")
    if parts:
        record_contract_event(contract, user, "; ".join(parts))


def queue_contract_notices(subsystem) -> None:
    today = timezone.now().date()
    soon = today + timedelta(days=30)
    week = today + timedelta(days=7)
    ending = HousingContract.objects.filter(
        subsystem=subsystem,
        is_active=True,
        contract_type__in=[
            HousingContract.ContractType.COMMERCIAL,
            HousingContract.ContractType.GRATUITOUS,
        ],
        valid_until__gte=today,
        valid_until__lte=soon,
        executor__isnull=False,
    ).select_related("executor")[:40]
    for contract in ending:
        _notify_once(
            contract.executor,
            subsystem,
            f"Срок договора {contract.contract_number} до {contract.valid_until:%d.%m.%Y}",
            reverse("uzhv-contract-edit", args=[contract.pk]),
        )
    due = HousingContract.objects.filter(
        subsystem=subsystem,
        application_status=HousingContract.ApplicationStatus.REVIEW,
        execution_on__isnull=False,
        execution_on__lte=week,
        executor__isnull=False,
    ).select_related("executor")[:60]
    for contract in due:
        when = "сегодня" if contract.execution_on <= today else "в ближайшие 7 дней"
        _notify_once(
            contract.executor,
            subsystem,
            f"Срок заявления {contract.contract_number} {when}",
            reverse("uzhv-contract-edit", args=[contract.pk]),
            urgent=contract.execution_on <= today,
        )


def _notify_once(user, subsystem, title: str, link: str, urgent: bool = False) -> None:
    from delayu.models import Notification

    if user is None:
        return
    today = timezone.now().date()
    if Notification.objects.filter(user=user, link=link, created_at__date=today).exists():
        return
    Notification.objects.create(
        user=user,
        subsystem=subsystem,
        title=title[:255],
        body="",
        link=link,
        level=Notification.Level.URGENT if urgent else Notification.Level.WARNING,
    )


# Постановление администрации Краснодара от 31.01.2023 № 398:
# п. 22 — отказ в услуге, п. 22.1 — передача жилья в собственность.
REGULATION_REFUSAL_REASONS = (
    "отсутствие у заявителя (представителя заявителя) права (полномочия) на получение муниципальной услуги",
    "представление заявления о предоставлении муниципальной услуги с нарушением установленных требований, а также представление документов, содержащих недостоверные сведения",
    "обращение заявителя об оказании муниципальной услуги, предоставление которой не осуществляется уполномоченным органом",
    "обращение (в письменном виде) заявителя с просьбой о прекращении предоставления муниципальной услуги",
    "отсутствие одного или нескольких документов, указанных в подразделе II.VI раздела II Административного регламента, обязанность по предоставлению которых возложена на заявителя",
    "жилое помещение не является объектом муниципального жилищного фонда муниципального образования город Краснодар",
    "представление заявителем документов, по форме и содержанию не соответствующих требованиям действующего законодательства",
    "испрашиваемый объект является объектом самовольного строительства и (или) самовольно перепланированным (переустроенным)",
    "использование ранее гражданином права на приобретение в собственность бесплатно в порядке приватизации жилого помещения в государственном и муниципальном жилищном фонде социального использования (за исключением обращения за получением муниципальной услуги совершеннолетнего гражданина, ставшего собственником занимаемого жилого помещения в порядке его приватизации до достижения им совершеннолетия)",
)


def refusal_choices(subsystem):
    from delayu.models import NSIClassifier

    names = list(REGULATION_REFUSAL_REASONS)
    classifier, _ = NSIClassifier.objects.get_or_create(
        subsystem=subsystem,
        code="uzhv_refusal_reason",
        defaults={
            "name": "Причины отказа по заявлению",
            "description": "К списку регламента можно добавить своё значение в НСИ.",
        },
    )
    for row in classifier.values.filter(is_active=True).order_by("sort_order", "name"):
        if row.name and row.name not in names:
            names.append(row.name)
    return [(name, name) for name in names]


def position_choices(subsystem) -> list[str]:
    from delayu.models_business import Position

    return list(
        Position.objects.filter(department__organization__subsystem=subsystem)
        .order_by("name")
        .values_list("name", flat=True)
        .distinct()
    )


def actor_service_position(user, subsystem) -> str:
    """Должность из профиля сотрудника. Если в профиле пусто — из назначения в этом контуре."""
    from delayu.models_business import UserAssignment, UserProfile

    if user is None or not getattr(user, "is_authenticated", False):
        return ""
    title = (
        UserProfile.objects.filter(user=user).values_list("position_title", flat=True).first() or ""
    ).strip()
    if title:
        return title
    row = (
        UserAssignment.objects.filter(user=user, department__organization__subsystem=subsystem)
        .select_related("position")
        .order_by("pk")
        .first()
    )
    if row is None or row.position_id is None:
        return ""
    return (row.position.name or "").strip()


def room_suggestions(contract, limit: int = 8):
    if not contract.premise_id:
        return []
    family = PrivatizationFamilyMember.objects.filter(premise_id=contract.premise_id).count()
    if family < 1:
        return []
    return list(
        MunicipalPremise.objects.filter(
            building__subsystem_id=contract.subsystem_id,
            status=MunicipalPremise.Status.FREE,
            rooms__gte=family,
        )
        .exclude(pk=contract.premise_id)
        .select_related("building")
        .order_by("rooms", "number")[:limit]
    )


def open_review_on_premise(premise_id, exclude_pk=None):
    qs = HousingContract.objects.filter(
        premise_id=premise_id,
        application_status=HousingContract.ApplicationStatus.REVIEW,
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.exists()


def active_social_on_premise(premise_id, exclude_pk=None):
    qs = HousingContract.objects.filter(
        premise_id=premise_id,
        contract_type=HousingContract.ContractType.SOCIAL,
        is_active=True,
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.exists()


def open_applications_on_free_premise(premise, exclude_pk=None) -> bool:
    if premise is None or premise.status != MunicipalPremise.Status.FREE:
        return False
    return open_review_on_premise(premise.pk, exclude_pk)


def year_registry(subsystem, year: int):
    return (
        HousingContract.objects.filter(subsystem=subsystem, signed_at__year=year)
        .select_related("citizen", "premise", "premise__building", "executor")
        .order_by("signed_at", "contract_number")
    )


def calendar_rows(subsystem, year: int, month: int, user):
    qs = HousingContract.objects.filter(
        subsystem=subsystem,
        contract_type=HousingContract.ContractType.PRIVATIZATION,
        execution_on__year=year,
        execution_on__month=month,
    ).select_related("citizen", "executor")
    qs = scope_contract_queryset(qs, user, subsystem)
    grouped: dict[date, list] = {}
    for contract in qs.order_by("execution_on", "contract_number"):
        grouped.setdefault(contract.execution_on, []).append(contract)
    return grouped


def applicants_with_birth(contract) -> list[dict]:
    rows = [{"name": contract.citizen.full_name, "birth": contract.citizen.birth_date}]
    if contract.premise_id:
        for member in PrivatizationFamilyMember.objects.filter(premise_id=contract.premise_id):
            if member.full_name == contract.citizen.full_name and member.birth_date == contract.citizen.birth_date:
                continue
            rows.append({"name": member.full_name, "birth": member.birth_date})
    return rows


def not_resettled(building):
    if building.condition != building.Condition.EMERGENCY and not building.in_resettlement_program:
        return []
    return list(
        building.premises.filter(status=MunicipalPremise.Status.OCCUPIED)
        .select_related("personal_account")
        .order_by("number")
    )

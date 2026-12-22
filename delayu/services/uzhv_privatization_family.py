"""Семья адреса приватизации и состав конкретной услуги.

Семья живёт на помещении и общая для всех услуг этого адреса.
Галочка участия относится только к одному договору-услуге.
"""
from datetime import date, datetime

from django.db import transaction

from delayu.models_uzhv import PrivatizationFamilyMember, PrivatizationServiceParticipant


def family_of(contract):
    if contract.premise_id:
        return PrivatizationFamilyMember.objects.filter(premise_id=contract.premise_id)
    return PrivatizationFamilyMember.objects.filter(participations__contract=contract).distinct()


def participant_ids(contract):
    return set(
        PrivatizationServiceParticipant.objects.filter(contract=contract).values_list(
            "member_id", flat=True
        )
    )


def family_rows(contract):
    chosen = participant_ids(contract)
    rows = []
    for member in family_of(contract):
        rows.append({"member": member, "chosen": member.pk in chosen})
    return rows


def _clean_name(value, limit=128):
    return " ".join(str(value or "").split())[:limit]


def as_birth_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


@transaction.atomic
def add_family_member(
    contract,
    *,
    last_name,
    first_name="",
    middle_name="",
    birth_date=None,
    comment="",
    share="",
    kinship="",
    registration="",
):
    if contract.premise_id is None:
        raise ValueError("Сначала укажите помещение: семья ведётся по адресу.")
    last_name = _clean_name(last_name)
    if not last_name:
        raise ValueError("Укажите фамилию.")
    return PrivatizationFamilyMember.objects.create(
        subsystem_id=contract.subsystem_id,
        premise_id=contract.premise_id,
        last_name=last_name,
        first_name=_clean_name(first_name),
        middle_name=_clean_name(middle_name),
        birth_date=birth_date,
        comment=_clean_name(comment, 255),
        share=_clean_name(share, 32),
        kinship=_clean_name(kinship, 64),
        registration=_clean_name(registration, 500),
    )


@transaction.atomic
def remove_family_member(contract, member_id):
    member = family_of(contract).filter(pk=member_id).first()
    if member is None:
        return False
    member.delete()
    return True


@transaction.atomic
def set_participants(contract, member_ids):
    allowed = {row.pk: row for row in family_of(contract)}
    chosen = {int(item) for item in member_ids if str(item).isdigit() and int(item) in allowed}
    current = participant_ids(contract)
    PrivatizationServiceParticipant.objects.filter(contract=contract).exclude(
        member_id__in=chosen
    ).delete()
    for member_id in chosen - current:
        PrivatizationServiceParticipant.objects.create(contract=contract, member_id=member_id)


def remember_imported_person(
    *,
    subsystem,
    premise,
    applicant_id,
    last_name,
    first_name="",
    middle_name="",
    birth_date=None,
    comment="",
):
    """Один заявитель адреса. Повторный вызов не создаёт вторую карточку."""
    birth_date = as_birth_date(birth_date)
    last_name = _clean_name(last_name) or "Не указано"
    first_name = _clean_name(first_name)
    middle_name = _clean_name(middle_name)
    comment = _clean_name(comment, 255)
    if applicant_id:
        member = PrivatizationFamilyMember.objects.filter(ugv_applicant_id=applicant_id).first()
        if member is not None:
            if member.premise_id is None and premise is not None:
                member.premise = premise
                member.save(update_fields=["premise"])
            return member
    member = PrivatizationFamilyMember.objects.create(
        subsystem=subsystem,
        premise=premise,
        ugv_applicant_id=applicant_id or None,
        last_name=last_name,
        first_name=first_name,
        middle_name=middle_name,
        birth_date=birth_date,
        comment=comment,
    )
    return member


def remember_participation(contract, member):
    if contract is None or member is None:
        return None
    row, _created = PrivatizationServiceParticipant.objects.get_or_create(
        contract=contract, member=member
    )
    return row

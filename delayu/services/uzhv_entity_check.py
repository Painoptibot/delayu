"""Проверка связей жилфонда: один человек на счёте, занятость по договору."""
from collections import defaultdict

from django.db import transaction
from django.db.models import Exists, OuterRef

from delayu.models_uzhv import (
    HousingContract,
    HousingPersonalAccount,
    HousingPersonalAccountMember,
    MunicipalPremise,
)

RELATION_RANK = {
    HousingPersonalAccountMember.Relation.HEAD: 0,
    HousingPersonalAccountMember.Relation.SPOUSE: 1,
    HousingPersonalAccountMember.Relation.CHILD: 2,
    HousingPersonalAccountMember.Relation.RELATIVE: 3,
    HousingPersonalAccountMember.Relation.OTHER: 4,
}


def person_name(citizen) -> str:
    return " ".join(
        part for part in (citizen.last_name, citizen.first_name, citizen.middle_name) if part and part != "—"
    )


@transaction.atomic
def repair_linked_entities() -> dict[str, int]:
    removed_members = 0
    kept_different_births = 0
    added_heads = 0
    occupied = 0

    grouped = defaultdict(list)
    for member in HousingPersonalAccountMember.objects.order_by("id"):
        name = " ".join((member.full_name or "").split())
        grouped[(member.account_id, name.lower())].append(member)
    for members in grouped.values():
        if len(members) < 2:
            continue
        births = {member.birth_date for member in members if member.birth_date}
        if len(births) > 1:
            kept_different_births += 1
            continue
        keeper = min(members, key=lambda member: (RELATION_RANK.get(member.relation, 9), member.id))
        birth = next(iter(births), None)
        if birth and keeper.birth_date is None:
            keeper.birth_date = birth
            keeper.save(update_fields=["birth_date"])
        for member in members:
            if member.id != keeper.id:
                member.delete()
                removed_members += 1

    for account in HousingPersonalAccount.objects.select_related("tenant_citizen"):
        citizen = account.tenant_citizen
        if citizen is None:
            continue
        name = person_name(citizen)
        if not name:
            continue
        exists = HousingPersonalAccountMember.objects.filter(
            account_id=account.id,
            full_name__iexact=name,
        ).exists()
        if exists:
            continue
        HousingPersonalAccountMember.objects.create(
            account=account,
            full_name=name[:255],
            relation=HousingPersonalAccountMember.Relation.HEAD,
            birth_date=citizen.birth_date,
            registered_from=account.opened_at,
        )
        added_heads += 1

    active = HousingContract.objects.filter(premise_id=OuterRef("pk"), is_active=True)
    updated = MunicipalPremise.objects.filter(status=MunicipalPremise.Status.FREE).filter(
        Exists(active)
    ).update(status=MunicipalPremise.Status.OCCUPIED)
    occupied += updated
    return {
        "removed_members": removed_members,
        "kept_different_births": kept_different_births,
        "added_heads": added_heads,
        "occupied": occupied,
    }

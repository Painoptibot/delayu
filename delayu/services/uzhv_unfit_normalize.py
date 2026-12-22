"""Приводит перечень непригодных к адресам жилфонда и ставит дома на карту."""
from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from django.db.models import Count

from delayu.services.uzhv_address import (
    _absorb_building,
    _move_children,
    parse_house_address,
)
from delayu.services.uzhv_normalize import normalize_premise_number

MARKER = "Источник: перечень непригодных на 21.10.2026"


def _identity(parsed):
    return (parsed.type_code, parsed.ordinal, parsed.name, parsed.house, parsed.corpus)


def _rank(building, counts):
    from_register = MARKER not in (building.notes or "")
    return (
        1 if from_register else 0,
        1 if building.latitude is not None else 0,
        counts.get(building.pk, 0),
        -building.pk,
    )


def normalize_unfit_houses(subsystem) -> dict[str, int]:
    """Склеивает дома перечня с уже существующими и записывает адрес в форме жилфонда."""
    from delayu.models_uzhv import (
        HousingContract,
        HousingInspection,
        HousingInspectionOrder,
        HousingPersonalAccount,
        HousingPersonalAccountMember,
        MunicipalBuilding,
        MunicipalPremise,
    )

    buildings = list(MunicipalBuilding.objects.filter(subsystem=subsystem))
    counts = {
        row["building_id"]: row["n"]
        for row in MunicipalPremise.objects.filter(building__subsystem=subsystem)
        .values("building_id")
        .annotate(n=Count("id"))
    }
    by_identity = defaultdict(list)
    for building in buildings:
        parsed = parse_house_address(building.address)
        if parsed.name and parsed.house:
            by_identity[_identity(parsed)].append(building)

    merged = rewritten = numbers = 0
    unfit_ids = set(
        MunicipalPremise.objects.filter(
            building__subsystem=subsystem, unfit_for_living=True
        ).values_list("building_id", flat=True)
    )
    with transaction.atomic():
        seen = set()
        for building in list(buildings):
            if building.pk not in unfit_ids or building.pk in seen:
                continue
            parsed = parse_house_address(building.address)
            if not parsed.name or not parsed.house:
                continue
            group = [
                item
                for item in by_identity.get(_identity(parsed), [])
                if item.pk not in seen or item.pk == building.pk
            ]
            districts = {parse_house_address(item.address).district for item in group}
            districts.discard("")
            if len(districts) > 1 and not parsed.district:
                group = [building]
            keeper = max(group, key=lambda item: _rank(item, counts))
            absorbed = False
            for other in group:
                if other.pk == keeper.pk:
                    continue
                _absorb_building(keeper, other)
                _move_children(
                    keeper,
                    other,
                    MunicipalPremise,
                    HousingContract,
                    HousingPersonalAccount,
                    HousingPersonalAccountMember,
                    HousingInspection,
                    HousingInspectionOrder,
                )
                other.delete()
                seen.add(other.pk)
                merged += 1
                absorbed = True
            if absorbed:
                keeper.save()
            seen.add(keeper.pk)
            if MARKER in (keeper.notes or "") or ", д. " not in keeper.address:
                shown = parse_house_address(keeper.address).display()
                if shown and shown != keeper.address:
                    clash = MunicipalBuilding.objects.filter(
                        subsystem=subsystem,
                        address_key=parse_house_address(shown).key,
                    ).exclude(pk=keeper.pk)
                    if not clash.exists():
                        keeper.address = shown
                        keeper.save()
                        rewritten += 1
        for premise in MunicipalPremise.objects.filter(
            building__subsystem=subsystem, unfit_for_living=True
        ):
            number = normalize_premise_number(premise.number)
            if number == premise.number:
                continue
            if MunicipalPremise.objects.filter(building_id=premise.building_id, number=number).exists():
                continue
            premise.number = number
            premise.save(update_fields=["number"])
            numbers += 1
    return {"merged": merged, "rewritten": rewritten, "numbers": numbers}


def geocode_unfit_houses(subsystem, *, limit: int = 400, log=None) -> int:
    from delayu.models_uzhv import MunicipalBuilding
    from delayu.services.uzhv_map import remember_coordinates

    houses = list(
        MunicipalBuilding.objects.filter(
            subsystem=subsystem,
            premises__unfit_for_living=True,
            latitude__isnull=True,
        ).distinct()[:limit]
    )
    saved = 0
    for index, house in enumerate(houses, start=1):
        saved += remember_coordinates([house], limit=1)
        if log and index % 25 == 0:
            log(f"GEO {index} {saved}")
    return saved

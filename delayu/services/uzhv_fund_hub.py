"""Жилфонд — центр обмена.

Модули записывают в жилфонд квартиры, занятость и результаты услуг.
Жилфонд забирает сведения САУМИ и собирает пакеты на возврат.
Запись в Oracle этим шагом не выполняется: текущая учётная запись только читает.
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation

from django.db import connection, transaction
from django.utils import timezone

from delayu.services.uzhv_saumi import (
    _building_index,
    ensure_saumi_storage,
    fill_linked_buildings,
    pulling,
    pull_buildings,
    queue_contract_for_saumi,
    resolve_building,
)


PACKAGE_KINDS = (
    "privatization_result",
    "hire_status",
    "accounting_stop",
    "unfit_decision",
    "occupancy_status",
)


def card_history_title(kind_label: str, number: str = "", happened_on: str = "") -> str:
    title = kind_label
    if number:
        title += " " + str(number)
    if happened_on:
        title += " от " + str(happened_on)[:10]
    return title


def package_table_row(kind: str, decision_number: str = "", status_text: str = "") -> dict:
    labels = {
        "privatization_result": "Результат приватизации",
        "hire_status": "Статус найма",
        "accounting_stop": "Снятие с учёта",
        "unfit_decision": "Решение о непригодности",
        "occupancy_status": "Статус занятости",
    }
    return {
        "kind": labels.get(kind, kind),
        "text": decision_number or status_text or "",
    }


def housing_package_kind(effect: str) -> str:
    if effect == "occupancy":
        return "occupancy_status"
    if effect == "accounting_stop":
        return "accounting_stop"
    return ""


def queue_package_kind(status: str) -> str:
    if status == "provided":
        return "occupancy_status"
    if status == "removed":
        return "accounting_stop"
    return ""


def match_page_bounds(page: int, size: int, total: int) -> tuple[int, int]:
    page = max(int(page or 1), 1)
    size = max(int(size or 40), 1)
    start = (page - 1) * size
    if start >= total and total:
        start = max(total - size, 0)
    return start, min(start + size, total)


def pull_count_view(result: dict) -> dict:
    return {
        "linked": int(result.get("linked") or 0),
        "created": int(result.get("created") or 0),
        "refreshed": int(result.get("refreshed") or 0),
        "skipped": int(result.get("skipped") or 0),
        "unmatched": int(result.get("unmatched") or 0),
        "ambiguous": int(result.get("ambiguous") or 0),
        "closed": int(result.get("closed") or 0),
    }


def package_record(
    kind: str,
    source_module: str,
    source_id: str,
    happened_on: str = "",
    decision_number: str = "",
    file_title: str = "",
    status_text: str = "",
) -> dict:
    """Поля пакета услуги. Адрес, этажность и площадь сюда не входят."""
    if kind not in PACKAGE_KINDS:
        raise ValueError(kind)
    return {
        "kind": kind,
        "source_module": source_module,
        "source_id": str(source_id),
        "happened_on": str(happened_on or ""),
        "decision_number": decision_number or "",
        "file_title": file_title or "",
        "status_text": status_text or "",
    }


def oracle_ready() -> bool:
    return bool(os.environ.get("UZHV_SAUMI_PASSWORD", "").strip())


def local_dump_ready() -> bool:
    return _raw_table_exists("buildings") and _raw_table_exists("address")


def _raw_table_exists(name: str) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = 'saumi_raw' AND table_name = %s
            """,
            [name],
        )
        return cursor.fetchone() is not None


def receive_apartment(subsystem, building_id, number, area="", rooms="") -> dict:
    """Приватизация и другие модули кладут квартиру в уже существующий дом."""
    from delayu.services.uzhv_journal import place_apartment

    return place_apartment(subsystem, building_id, number, area, rooms)


def receive_occupancy(premise, old_premise_id: int | None = None) -> None:
    """Договор найма или приватизации обновляет занятость помещения."""
    from delayu.models_uzhv import MunicipalPremise
    from delayu.services.uzhv_contracts import sync_premise_occupancy

    sync_premise_occupancy(premise)
    if old_premise_id and (premise is None or old_premise_id != premise.pk):
        previous = MunicipalPremise.objects.filter(pk=old_premise_id).first()
        if previous is not None:
            sync_premise_occupancy(previous)








def ensure_premise_link(premise) -> None:
    if premise is None or not getattr(premise, "pk", None):
        return
    ensure_saumi_storage()
    from delayu.models_uzhv import UzhvSaumiLink

    if UzhvSaumiLink.objects.filter(premise=premise, kind=UzhvSaumiLink.Kind.PREMISE).exists():
        return
    if not local_dump_ready():
        return
    building = premise.building
    link = UzhvSaumiLink.objects.filter(
        building=building, kind=UzhvSaumiLink.Kind.BUILDING
    ).first()
    if link is None:
        pull_local_dump(building.subsystem, building_ids=[building.pk])
        link = UzhvSaumiLink.objects.filter(
            building=building, kind=UzhvSaumiLink.Kind.BUILDING
        ).first()
    if link is None:
        return
    _link_apartments_for_houses(building.subsystem, {link.saumi_key: building.pk})


def pull_into_fund(subsystem) -> dict:
    """Жилфонд забирает жилые дома и квартиры. Недостающие создаются."""
    if oracle_ready():
        result = pull_buildings(subsystem, limit=0, scan=0)
        result["source"] = "oracle"
        result["premises_linked"] = 0
        result["premises_created"] = 0
        if local_dump_ready():
            local = pull_local_dump(subsystem)
            result["premises_linked"] = local["premises_linked"]
            result["premises_created"] = local["premises_created"]
            result["local_houses"] = local["linked"]
        return result
    if local_dump_ready():
        return pull_local_dump(subsystem)
    return {
        "source": "none",
        "linked": 0,
        "refreshed": 0,
        "unmatched": 0,
        "premises_linked": 0,
        "premises_created": 0,
        "error": "Нет ни пароля чтения САУМИ, ни локальной выгрузки.",
    }


def send_from_fund(subsystem) -> dict:
    """Собирает неотправленные пакеты жилфонда. В САУМИ они пока не записываются."""
    ensure_saumi_storage()
    from delayu.models_uzhv import UzhvSaumiChange

    from delayu.models_uzhv import UzhvSaumiPackage

    pending = UzhvSaumiPackage.objects.filter(subsystem=subsystem, sent_at__isnull=True, unlinked=False).count()
    return {
        "prepared": pending,
        "written": 0,
        "reason": "Пакеты собраны жилфондом. Запись в САУМИ ждёт права записи.",
    }


def exchange_summary(subsystem) -> dict:
    ensure_saumi_storage()
    from delayu.models_uzhv import (
        MunicipalBuilding,
        MunicipalPremise,
        UzhvSaumiLink,
        UzhvSaumiMatch,
        UzhvSaumiPackage,
    )

    pending = list(
        UzhvSaumiPackage.objects.filter(subsystem=subsystem, sent_at__isnull=True, unlinked=False)
        .select_related("link", "building", "premise")
        .order_by("-created_at")[:40]
    )
    unlinked = list(
        UzhvSaumiPackage.objects.filter(subsystem=subsystem, unlinked=True, sent_at__isnull=True)
        .select_related("building", "premise")
        .order_by("-created_at")[:40]
    )
    matches = match_queue_rows(subsystem, page=1, query="")["rows"]
    return {
        "houses": MunicipalBuilding.objects.filter(subsystem=subsystem).count(),
        "premises": MunicipalPremise.objects.filter(building__subsystem=subsystem).count(),
        "houses_linked": UzhvSaumiLink.objects.filter(
            subsystem=subsystem, kind=UzhvSaumiLink.Kind.BUILDING
        ).count(),
        "premises_linked": UzhvSaumiLink.objects.filter(
            subsystem=subsystem, kind=UzhvSaumiLink.Kind.PREMISE
        ).count(),
        "closed": UzhvSaumiLink.objects.filter(subsystem=subsystem, closed_in_saumi=True).count(),
        "pending": UzhvSaumiPackage.objects.filter(
            subsystem=subsystem, sent_at__isnull=True, unlinked=False
        ).count(),
        "pending_rows": pending,
        "unlinked_rows": unlinked,
        "unlinked": UzhvSaumiPackage.objects.filter(subsystem=subsystem, unlinked=True).count(),
        "match_rows": matches,
        "match_queue": UzhvSaumiMatch.objects.filter(subsystem=subsystem, resolution="").count(),
        "match_page": 1,
        "match_pages": 1,
        "match_query": "",
        "oracle_ready": oracle_ready(),
        "local_dump": local_dump_ready(),
    }


def building_feed(building) -> dict:
    """Что модули уже положили в этот дом."""
    from delayu.models_uzhv import HousingContract, HousingCourtCase, HousingInspection, UzhvSaumiLink, UzhvSaumiPackage

    ensure_saumi_storage()
    inspections = list(
        HousingInspection.objects.filter(building=building).order_by("-planned_date")[:8]
    )
    contracts = HousingContract.objects.filter(premise__building=building).count()
    privatizations = HousingContract.objects.filter(
        premise__building=building, contract_type="privatization"
    ).count()
    court_cases = HousingCourtCase.objects.filter(building=building).count()
    premise_links = {
        row.premise_id: row.saumi_key
        for row in UzhvSaumiLink.objects.filter(
            premise__building=building, kind=UzhvSaumiLink.Kind.PREMISE
        )
    }
    outbound = list(
        UzhvSaumiPackage.objects.filter(building=building).order_by("-created_at")[:12]
    )
    return {
        "inspections": inspections,
        "contracts": contracts,
        "privatizations": privatizations,
        "court_cases": court_cases,
        "premise_links": premise_links,
        "outbound": outbound[:12],
    }


def shared_house_action(*, shared_key: bool, fund_houses: int, ambiguous: bool) -> str:
    """Несколько домов САУМИ с одним ключом адреса остаются одним домом жилфонда."""
    if ambiguous or fund_houses > 1:
        return "queue"
    if not shared_key:
        return "unique"
    if fund_houses == 1:
        return "link_one"
    return "create_one"


def house_match_state(address: str, by_key: dict, by_identity: dict) -> tuple[str, list[int]]:
    from delayu.services.uzhv_address import parse_house_address
    from delayu.services.uzhv_saumi import normalize_saumi_address

    parsed = parse_house_address(normalize_saumi_address(address))
    if not parsed.name or not parsed.house:
        return "unparseable", []
    found = by_key.get(parsed.key)
    if found:
        return "one", [found]
    candidates = list(by_identity.get(parsed.identity, []))
    if len(candidates) > 1:
        return "ambiguous", candidates
    if len(candidates) == 1:
        return "one", candidates
    return "none", []


def write_fund_event(building, *, kind, title, source_module, source_id="", premise=None, actor=None, happened_at=None):
    from delayu.models_uzhv import UzhvFundEvent

    if building is None:
        return None
    ensure_saumi_storage()
    source_id = str(source_id or "")
    existing = UzhvFundEvent.objects.filter(
        building=building,
        premise=premise,
        kind=kind,
        source_module=source_module,
        source_id=source_id,
    ).first()
    if existing is not None:
        return existing
    return UzhvFundEvent.objects.create(
        subsystem_id=building.subsystem_id,
        building=building,
        premise=premise,
        source_module=source_module,
        source_id=source_id,
        kind=kind,
        title=title[:255],
        happened_at=happened_at or timezone.now(),
        actor=actor,
    )


def _queue_match(subsystem, *, saumi_key, kind, seen_address, reason, candidate_ids):
    from delayu.models_uzhv import UzhvSaumiMatch

    row, _created = UzhvSaumiMatch.objects.update_or_create(
        subsystem=subsystem,
        kind=kind,
        saumi_key=str(saumi_key),
        defaults={
            "seen_address": (seen_address or "")[:500],
            "reason": reason,
            "candidate_ids": candidate_ids or [],
            "resolution": "",
            "skip_reason": "",
        },
    )
    return row


def _close_match(subsystem, *, kind, saumi_key, building=None, building_id=None, premise=None, resolution="linked"):
    from delayu.models_uzhv import UzhvSaumiMatch

    values = {"resolution": resolution}
    if building is not None:
        values["building"] = building
    if building_id is not None:
        values["building_id"] = building_id
    if premise is not None:
        values["premise"] = premise
    UzhvSaumiMatch.objects.filter(
        subsystem=subsystem,
        kind=kind,
        saumi_key=str(saumi_key),
        resolution="",
    ).update(**values)


def pull_local_dump(subsystem, building_ids: list[int] | None = None) -> dict:
    """Забирает жилые дома и квартиры выгрузки: связывает, создаёт или ставит в очередь."""
    ensure_saumi_storage()
    from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise, UzhvFundEvent, UzhvSaumiLink, UzhvSaumiMatch
    from delayu.services.uzhv_address import parse_house_address
    from delayu.services.uzhv_saumi import fill_empty_from_saumi, normalize_saumi_address
    from delayu.services.uzhv_saumi_inbound import read_apartment_set, read_history_set, read_house_set

    houses = read_house_set()
    apartments = read_apartment_set()
    _attach_current_state(houses)
    _attach_current_state(apartments)
    if building_ids:
        allowed_links = set(
            UzhvSaumiLink.objects.filter(
                subsystem=subsystem,
                kind=UzhvSaumiLink.Kind.BUILDING,
                building_id__in=building_ids,
            ).values_list("saumi_key", flat=True)
        )
        houses = [row for row in houses if row["saumi_key"] in allowed_links]
        apartments = [row for row in apartments if row["parent_key"] in allowed_links]
    by_key, by_identity = _building_index(subsystem)
    if building_ids:
        allowed = set(building_ids)
        by_key = {key: pk for key, pk in by_key.items() if pk in allowed}
        by_identity = {
            key: [pk for pk in ids if pk in allowed]
            for key, ids in by_identity.items()
        }
        by_identity = {key: ids for key, ids in by_identity.items() if ids}

    key_counts = {}
    for row in houses:
        parsed = parse_house_address(normalize_saumi_address(row["address"]))
        if parsed.name and parsed.house:
            key_counts[parsed.key] = key_counts.get(parsed.key, 0) + 1

    existing = {
        row.saumi_key: row
        for row in UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.BUILDING)
    }
    by_building = {row.building_id: row for row in existing.values() if row.building_id}
    now = timezone.now()
    created = refreshed = linked = unmatched = ambiguous = closed = 0
    linked_map = {}
    seen_house_keys = set()

    with pulling():
        for row in houses:
            seen_house_keys.add(row["saumi_key"])
            snapshot = _house_snapshot(row)
            current = existing.get(row["saumi_key"])
            if current is not None and current.building_id:
                if building_ids and current.building_id not in set(building_ids):
                    continue
                current.object_key = row["object_key"]
                current.seen_address = (row["address"] or row["name"])[:500]
                current.snapshot = snapshot
                current.pulled_at = now
                current.last_seen_at = now
                current.closed_in_saumi = bool(row["closed"])
                current.save(
                    update_fields=[
                        "object_key",
                        "seen_address",
                        "snapshot",
                        "pulled_at",
                        "last_seen_at",
                        "closed_in_saumi",
                    ]
                )
                refreshed += 1
                linked_map[row["saumi_key"]] = current.building_id
                _close_match(
                    subsystem,
                    kind="building",
                    saumi_key=row["saumi_key"],
                    building=current.building,
                )
                if row["closed"]:
                    closed += 1
                continue

            state, candidates = house_match_state(row["address"], by_key, by_identity)
            parsed = parse_house_address(normalize_saumi_address(row["address"]))
            shared_key = bool(parsed.name and parsed.house and key_counts.get(parsed.key, 0) > 1)
            building_id = candidates[0] if state == "one" else None
            fund_houses = len(by_identity.get(parsed.identity, [])) if parsed.identity else 0
            if parsed.key in by_key:
                fund_houses = max(fund_houses, 1)
            action = shared_house_action(
                shared_key=shared_key,
                fund_houses=fund_houses if state != "ambiguous" else max(fund_houses, 2),
                ambiguous=state == "ambiguous",
            )
            if state == "unparseable" or not row["address"]:
                _queue_match(
                    subsystem,
                    saumi_key=row["saumi_key"],
                    kind="building",
                    seen_address=row["address"] or row["name"],
                    reason="unparseable_address",
                    candidate_ids=[],
                )
                unmatched += 1
                continue
            if state == "ambiguous" or action == "queue":
                _queue_match(
                    subsystem,
                    saumi_key=row["saumi_key"],
                    kind="building",
                    seen_address=row["address"],
                    reason="ambiguous_address",
                    candidate_ids=candidates,
                )
                ambiguous += 1
                continue
            if shared_key:
                if building_id is None and parsed.key in by_key:
                    building_id = by_key[parsed.key]
                if building_id is None:
                    building = MunicipalBuilding(subsystem=subsystem, address=row["address"][:500])
                    fill_empty_from_saumi(building, snapshot)
                    building.save()
                    building_id = building.pk
                    by_key[building.address_key] = building_id
                    by_identity.setdefault(parsed.identity, []).append(building_id)
                    created += 1
                    write_fund_event(
                        building,
                        kind="pull",
                        title="Дом создан из САУМИ",
                        source_module="saumi",
                        source_id=row["saumi_key"],
                    )
            elif building_id:
                owner = by_building.get(building_id)
                if owner is not None and owner.saumi_key != row["saumi_key"]:
                    _queue_match(
                        subsystem,
                        saumi_key=row["saumi_key"],
                        kind="building",
                        seen_address=row["address"],
                        reason="duplicate_key",
                        candidate_ids=[building_id],
                    )
                    unmatched += 1
                    continue
            else:
                if parsed.key in by_key:
                    _queue_match(
                        subsystem,
                        saumi_key=row["saumi_key"],
                        kind="building",
                        seen_address=row["address"],
                        reason="address_key_collision",
                        candidate_ids=[by_key[parsed.key]],
                    )
                    unmatched += 1
                    continue
                building = MunicipalBuilding(subsystem=subsystem, address=row["address"][:500])
                fill_empty_from_saumi(building, snapshot)
                building.save()
                building_id = building.pk
                by_key[building.address_key] = building_id
                by_identity.setdefault(parsed.identity, []).append(building_id)
                created += 1
                write_fund_event(
                    building,
                    kind="pull",
                    title="Дом создан из САУМИ",
                    source_module="saumi",
                    source_id=row["saumi_key"],
                )

            link = UzhvSaumiLink.objects.create(
                subsystem=subsystem,
                kind=UzhvSaumiLink.Kind.BUILDING,
                saumi_key=row["saumi_key"],
                object_key=row["object_key"],
                source_table="BUILDINGS",
                building_id=building_id,
                seen_address=(row["address"] or row["name"])[:500],
                snapshot=snapshot,
                pulled_at=now,
                last_seen_at=now,
                closed_in_saumi=bool(row["closed"]),
            )
            existing[row["saumi_key"]] = link
            by_building[building_id] = link
            linked_map[row["saumi_key"]] = building_id
            linked += 1
            _close_match(
                subsystem,
                kind="building",
                saumi_key=row["saumi_key"],
                building_id=building_id,
            )
            if row["closed"]:
                closed += 1

        fill_linked_buildings(subsystem)

        existing_premises = {
            (item.building_id, item.number.lower()): item
            for item in MunicipalPremise.objects.filter(building_id__in=set(linked_map.values()) or [0])
        }
        existing_premise_links = {
            row.saumi_key: row
            for row in UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.PREMISE)
        }
        taken_premises = {row.premise_id for row in existing_premise_links.values() if row.premise_id}
        parent_numbers = {}
        for row in apartments:
            number = (row["number"] or "").strip()
            if row["parent_key"] and number:
                parent_numbers.setdefault((row["parent_key"], number.lower()), 0)
                parent_numbers[(row["parent_key"], number.lower())] += 1

        premises_created = premises_linked = premises_unmatched = 0
        seen_apartment_keys = set()
        for row in apartments:
            seen_apartment_keys.add(row["saumi_key"])
            current = existing_premise_links.get(row["saumi_key"])
            building_id = linked_map.get(row["parent_key"])
            number = (row["number"] or "").strip()
            snapshot = _apartment_snapshot(row)
            if current is not None and current.premise_id:
                current.object_key = row["object_key"]
                current.snapshot = snapshot
                current.pulled_at = now
                current.last_seen_at = now
                current.closed_in_saumi = bool(row["closed"])
                current.save(update_fields=["object_key", "snapshot", "pulled_at", "last_seen_at", "closed_in_saumi"])
                _mark_unfit_from_saumi(current.premise, row)
                premises_linked += 1
                _close_match(
                    subsystem,
                    kind="premise",
                    saumi_key=row["saumi_key"],
                    building=current.building,
                    premise=current.premise,
                )
                if row["closed"]:
                    closed += 1
                continue
            if not building_id or not number or len(number) > 32:
                _queue_match(
                    subsystem,
                    saumi_key=row["saumi_key"],
                    kind="premise",
                    seen_address=number or row["name"],
                    reason="unparseable_address",
                    candidate_ids=[building_id] if building_id else [],
                )
                premises_unmatched += 1
                continue
            if parent_numbers.get((row["parent_key"], number.lower()), 0) > 1:
                _queue_match(
                    subsystem,
                    saumi_key=row["saumi_key"],
                    kind="premise",
                    seen_address=number,
                    reason="duplicate_key",
                    candidate_ids=[building_id],
                )
                premises_unmatched += 1
                continue
            premise = existing_premises.get((building_id, number.lower()))
            if premise is None:
                premise = MunicipalPremise.objects.create(
                    building_id=building_id,
                    number=number,
                    area_sqm=_area(row["square"]),
                )
                existing_premises[(building_id, number.lower())] = premise
                premises_created += 1
            elif premise.area_sqm is None:
                area = _area(row["square"])
                if area is not None:
                    premise.area_sqm = area
                    premise.save(update_fields=["area_sqm"])
            _mark_unfit_from_saumi(premise, row)
            if premise.pk in taken_premises:
                _queue_match(
                    subsystem,
                    saumi_key=row["saumi_key"],
                    kind="premise",
                    seen_address=number,
                    reason="duplicate_key",
                    candidate_ids=[building_id],
                )
                premises_unmatched += 1
                continue
            UzhvSaumiLink.objects.create(
                subsystem=subsystem,
                kind=UzhvSaumiLink.Kind.PREMISE,
                saumi_key=row["saumi_key"],
                object_key=row["object_key"],
                source_table="BUILDINGS",
                building_id=building_id,
                premise=premise,
                seen_address=number[:500],
                snapshot=snapshot,
                pulled_at=now,
                last_seen_at=now,
                closed_in_saumi=bool(row["closed"]),
            )
            taken_premises.add(premise.pk)
            premises_linked += 1
            _close_match(
                subsystem,
                kind="premise",
                saumi_key=row["saumi_key"],
                building_id=building_id,
                premise=premise,
            )
            if row["closed"]:
                closed += 1

        for link in UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.BUILDING):
            if link.saumi_key not in seen_house_keys and not link.closed_in_saumi:
                link.closed_in_saumi = True
                link.save(update_fields=["closed_in_saumi"])
                closed += 1
        for link in UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.PREMISE):
            if link.saumi_key not in seen_apartment_keys and not link.closed_in_saumi:
                link.closed_in_saumi = True
                link.save(update_fields=["closed_in_saumi"])
                closed += 1

        object_keys = list(
            UzhvSaumiLink.objects.filter(subsystem=subsystem)
            .exclude(object_key="")
            .values_list("object_key", flat=True)
        )
        links_by_object = {
            link.object_key: link
            for link in UzhvSaumiLink.objects.filter(subsystem=subsystem).exclude(object_key="")
            if link.building_id
        }
        known = set(
            UzhvFundEvent.objects.filter(subsystem=subsystem, kind="saumi_history").values_list(
                "source_id", "building_id", "premise_id"
            )
        )
        events = []
        for start in range(0, len(object_keys), 500):
            history = read_history_set(object_keys[start : start + 500])
            for item in history:
                link = links_by_object.get(item["object_id"])
                marker = (item["document_id"], link.building_id if link else None, link.premise_id if link else None)
                if link is None or marker in known:
                    continue
                known.add(marker)
                from delayu.services.uzhv_saumi_inbound import history_title

                happened = now
                if item["date"]:
                    try:
                        happened = timezone.datetime.fromisoformat(str(item["date"])[:19])
                        if timezone.is_naive(happened):
                            happened = timezone.make_aware(happened)
                    except ValueError:
                        happened = now
                events.append(
                    UzhvFundEvent(
                        subsystem=subsystem,
                        building_id=link.building_id,
                        premise_id=link.premise_id,
                        source_module="saumi",
                        source_id=item["document_id"],
                        kind="saumi_history",
                        title=history_title(
                            item["number"],
                            item["date"],
                            item.get("type_id") or "",
                            item.get("movement_type_id") or "",
                        )[:255],
                        happened_at=happened,
                    )
                )
        if events:
            UzhvFundEvent.objects.bulk_create(events, batch_size=500)

    match_open = UzhvSaumiMatch.objects.filter(subsystem=subsystem, resolution="").count()
    return {
        "source": "local",
        "linked": linked,
        "created": created,
        "refreshed": refreshed,
        "unmatched": unmatched + premises_unmatched,
        "ambiguous": ambiguous,
        "closed": closed,
        "skipped": skipped_non_housing(),
        "scanned": len(houses) + len(apartments),
        "premises_linked": premises_linked,
        "premises_created": premises_created,
        "match_queue": match_open,
        "houses_linked": UzhvSaumiLink.objects.filter(
            subsystem=subsystem, kind=UzhvSaumiLink.Kind.BUILDING
        ).count(),
        "fund_houses": MunicipalBuilding.objects.filter(subsystem=subsystem).count(),
    }


def skipped_non_housing() -> int:
    from delayu.services.uzhv_saumi_inbound import classify_dump_row, _clean
    from django.db import connection

    if not connection:
        return 0
    count = 0
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT split_part(l.raw, ';', 4), a.appartment
            FROM saumi_raw.buildings b
            LEFT JOIN saumi_raw.address a ON a.id = b.address_id
            LEFT JOIN saumi_raw.saumi_objects_line l
              ON split_part(l.raw, ';', 1) = b.objects_id::text
            """
        )
        for name, apartment in cursor.fetchall():
            if classify_dump_row(_clean(name), _clean(apartment)) == "skip":
                count += 1
    return count


def _dump_houses() -> list[dict]:
    rows = []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT b.id, b.objects_id, b.square, b.floorcount, b.buildyear, b.enteryear,
                   b.kadastrno, b.apart_count, a.streets_id, a.house, a.house_char,
                   split_part(l.raw, ';', 4), split_part(l.raw, ';', 6)
            FROM saumi_raw.buildings b
            JOIN saumi_raw.address a ON a.id = b.address_id
            LEFT JOIN saumi_raw.saumi_objects_line l
              ON split_part(l.raw, ';', 1) = b.objects_id::text
            WHERE a.appartment IS NULL OR a.appartment = ''
            """
        )
        for record in cursor.fetchall():
            rows.append(
                {
                    "saumi_key": str(record[0]),
                    "object_key": "" if record[1] is None else str(record[1]),
                    "square": record[2],
                    "floors": record[3],
                    "year_built": record[4],
                    "year_entered": record[5],
                    "cadastral": record[6] or "",
                    "apartments": record[7],
                    "streets_id": record[8],
                    "house": record[9] or "",
                    "house_char": record[10] or "",
                    "name": _clean(record[11]),
                    "address": _clean(record[12]),
                }
            )
    return rows


def _dump_apartments(house_keys: list[str]) -> list[dict]:
    if not house_keys:
        return []
    rows = []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT apt.id, apt.objects_id, apt.square, addr.appartment,
                   house.id, house_addr.streets_id, house_addr.house, house_addr.house_char
            FROM saumi_raw.buildings house
            JOIN saumi_raw.address house_addr ON house_addr.id = house.address_id
            JOIN saumi_raw.address addr
              ON addr.streets_id = house_addr.streets_id
             AND COALESCE(addr.house, '') = COALESCE(house_addr.house, '')
             AND COALESCE(addr.house_char, '') = COALESCE(house_addr.house_char, '')
             AND addr.appartment IS NOT NULL AND addr.appartment <> ''
            JOIN saumi_raw.buildings apt ON apt.address_id = addr.id
            WHERE house.id::text = ANY(%s)
            """,
            [house_keys],
        )
        for record in cursor.fetchall():
            rows.append(
                {
                    "saumi_key": str(record[0]),
                    "object_key": "" if record[1] is None else str(record[1]),
                    "square": record[2],
                    "number": _clean(record[3]),
                    "house_key": str(record[4]),
                }
            )
    return rows


def _link_apartments_for_houses(subsystem, linked_map: dict[str, int]) -> dict:
    from delayu.models_uzhv import MunicipalPremise, UzhvSaumiLink

    created = linked = 0
    apartments = _dump_apartments(list(linked_map))
    existing_premises = {
        (item.building_id, item.number.lower()): item
        for item in MunicipalPremise.objects.filter(building_id__in=set(linked_map.values()))
    }
    existing_links = {
        row.saumi_key: row
        for row in UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.PREMISE)
    }
    taken_premises = {row.premise_id for row in existing_links.values() if row.premise_id}
    now = timezone.now()
    with pulling():
        with transaction.atomic():
            for row in apartments:
                building_id = linked_map.get(row["house_key"])
                number = row["number"]
                if not building_id or not number or len(number) > 32:
                    continue
                premise = existing_premises.get((building_id, number.lower()))
                if premise is None:
                    premise = MunicipalPremise.objects.create(
                        building_id=building_id,
                        number=number,
                        area_sqm=_area(row["square"]),
                    )
                    existing_premises[(building_id, number.lower())] = premise
                    created += 1
                elif premise.area_sqm is None:
                    area = _area(row["square"])
                    if area is not None:
                        premise.area_sqm = area
                        premise.save(update_fields=["area_sqm"])
                current = existing_links.get(row["saumi_key"])
                if current is not None:
                    linked += 1
                    continue
                if premise.pk in taken_premises:
                    continue
                UzhvSaumiLink.objects.create(
                    subsystem=subsystem,
                    kind=UzhvSaumiLink.Kind.PREMISE,
                    saumi_key=row["saumi_key"],
                    object_key=row["object_key"],
                    source_table="BUILDINGS",
                    building_id=building_id,
                    premise=premise,
                    seen_address=number[:500],
                    snapshot={"Площадь, м²": "" if row["square"] is None else str(row["square"])},
                    pulled_at=now,
                )
                taken_premises.add(premise.pk)
                linked += 1
    return {"created": created, "linked": linked}


def _put_snapshot(snapshot: dict, label: str, value) -> None:
    text = "" if value is None else str(value).strip()
    if text:
        snapshot[label] = text


def _house_snapshot(row: dict) -> dict:
    snapshot = {}
    _put_snapshot(snapshot, "Этажность", row.get("floors"))
    _put_snapshot(snapshot, "Год постройки", row.get("year_built"))
    _put_snapshot(snapshot, "Год ввода", row.get("year_entered"))
    _put_snapshot(snapshot, "Дата ввода", row.get("enter_date"))
    _put_snapshot(snapshot, "Общая площадь, м²", row.get("square"))
    _put_snapshot(snapshot, "Жилая площадь, м²", row.get("living_square"))
    _put_snapshot(snapshot, "Полезная площадь, м²", row.get("useful_square"))
    _put_snapshot(snapshot, "Вспомогательная площадь, м²", row.get("help_square"))
    _put_snapshot(snapshot, "Кадастровый номер здания", row.get("cadastral"))
    _put_snapshot(snapshot, "Кадастровый номер основания", row.get("cadastral_base"))
    _put_snapshot(snapshot, "Дата кадастрового номера", row.get("cadastral_date"))
    _put_snapshot(snapshot, "Квартир по САУМИ", row.get("apartments"))
    _put_snapshot(snapshot, "Литера", row.get("liter"))
    _put_snapshot(snapshot, "Уровень", row.get("levelname"))
    _put_snapshot(snapshot, "Подземных этажей", row.get("floors_in"))
    _put_snapshot(snapshot, "Тип строения", row.get("build_type"))
    _put_snapshot(snapshot, "Материал стен", row.get("build_material"))
    _put_snapshot(snapshot, "Назначение", row.get("build_purpose"))
    _put_snapshot(snapshot, "Недвижимость", row.get("is_real_estate"))
    _put_snapshot(snapshot, "Количество мест", row.get("places"))
    if row.get("name"):
        snapshot["Описание"] = row["name"][:200]
    _put_snapshot(snapshot, "Сведения о здании", (row.get("info") or "")[:500])
    if row.get("exists_since"):
        snapshot["Дата начала"] = str(row["exists_since"])[:10]
    if row.get("exists_end"):
        snapshot["Дата окончания"] = str(row["exists_end"])[:10]
    _put_snapshot(snapshot, "Дата изменения", row.get("change_date"))
    _put_snapshot(snapshot, "Документ изменения", row.get("change_doc"))
    if row.get("do_not_live") not in (None, ""):
        from delayu.services.uzhv_saumi_inbound import do_not_live_flag

        snapshot["Не проживать"] = "да" if do_not_live_flag(row.get("do_not_live")) else "нет"
    for label, key in (
        ("Электричество", "electric"),
        ("Водоснабжение", "water"),
        ("Горячая вода", "hot_water"),
        ("Хозяйственный водопровод", "household_water"),
        ("Канализация", "drain"),
        ("Газ", "gas"),
        ("Вентиляция", "vent"),
        ("Лифт", "lift"),
        ("Мусоропровод", "garbage"),
        ("Телефон", "phone"),
        ("Телевидение", "tv"),
        ("На фасаде", "facade"),
    ):
        _put_snapshot(snapshot, label, row.get(key))
    if row.get("movement_type_id"):
        snapshot["Вид движения"] = str(row["movement_type_id"])
    if row.get("share"):
        snapshot["Доля"] = str(row["share"])
    if row.get("state_id"):
        snapshot["Состояние"] = str(row["state_id"])
    return snapshot


def _apartment_snapshot(row: dict) -> dict:
    snapshot = {"Площадь, м²": "" if row.get("square") is None else str(row["square"])}
    _put_snapshot(snapshot, "Жилая площадь, м²", row.get("living_square"))
    _put_snapshot(snapshot, "Полезная площадь, м²", row.get("useful_square"))
    _put_snapshot(snapshot, "Вспомогательная площадь, м²", row.get("help_square"))
    _put_snapshot(snapshot, "Кадастровый номер", row.get("cadastral"))
    _put_snapshot(snapshot, "Кадастровый номер основания", row.get("cadastral_base"))
    _put_snapshot(snapshot, "Дата кадастрового номера", row.get("cadastral_date"))
    _put_snapshot(snapshot, "Этаж", row.get("floor"))
    _put_snapshot(snapshot, "Уровень", row.get("levelname"))
    if row.get("name"):
        snapshot["Описание"] = row["name"][:200]
    _put_snapshot(snapshot, "Сведения о здании", (row.get("info") or "")[:500])
    if row.get("exists_since"):
        snapshot["Дата начала"] = str(row["exists_since"])[:10]
    if row.get("exists_end"):
        snapshot["Дата окончания"] = str(row["exists_end"])[:10]
    _put_snapshot(snapshot, "Дата изменения", row.get("change_date"))
    _put_snapshot(snapshot, "Документ изменения", row.get("change_doc"))
    if row.get("do_not_live") not in (None, ""):
        from delayu.services.uzhv_saumi_inbound import do_not_live_flag

        snapshot["Не проживать"] = "да" if do_not_live_flag(row.get("do_not_live")) else "нет"
    if row.get("movement_type_id"):
        snapshot["Вид движения"] = str(row["movement_type_id"])
    if row.get("share"):
        snapshot["Доля"] = str(row["share"])
    if row.get("state_id"):
        snapshot["Состояние"] = str(row["state_id"])
    return snapshot


def _attach_current_state(rows: list[dict]) -> None:
    from delayu.services.uzhv_saumi_inbound import read_current_state_set

    keys = [row["object_key"] for row in rows if row.get("object_key")]
    found = {}
    for start in range(0, len(keys), 500):
        found.update(read_current_state_set(keys[start : start + 500]))
    for row in rows:
        state = found.get(row.get("object_key") or "")
        if not state:
            continue
        row["movement_type_id"] = state["movement_type_id"]
        row["share"] = state["share"]
        row["state_id"] = state["state_id"]


def _mark_unfit_from_saumi(premise, row: dict) -> None:
    from delayu.services.uzhv_saumi_inbound import do_not_live_flag

    if premise is None or not do_not_live_flag(row.get("do_not_live")):
        return
    if premise.unfit_for_living:
        return
    premise.unfit_for_living = True
    premise.save(update_fields=["unfit_for_living"])


def _street_house_index(subsystem, building_ids: list[int] | None) -> dict[tuple[str, str], list[int]]:
    from delayu.models_uzhv import MunicipalBuilding
    from delayu.services.uzhv_address import parse_house_address

    qs = MunicipalBuilding.objects.filter(subsystem=subsystem).only("id", "address")
    if building_ids:
        qs = qs.filter(pk__in=building_ids)
    index: dict[tuple[str, str], list[int]] = {}
    for building in qs:
        parsed = parse_house_address(building.address)
        if parsed.name and parsed.house:
            index.setdefault((parsed.name, parsed.house), []).append(building.pk)
    return index


def _unique_street_house(address: str, index: dict[tuple[str, str], list[int]]) -> int | None:
    from delayu.services.uzhv_address import parse_house_address
    from delayu.services.uzhv_saumi import normalize_saumi_address

    parsed = parse_house_address(normalize_saumi_address(address))
    if not parsed.name or not parsed.house:
        return None
    found = index.get((parsed.name, parsed.house))
    if found and len(found) == 1:
        return found[0]
    return None


def _clean(value) -> str:
    return str(value or "").strip().strip('"')


def _area(value):
    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if number <= 0:
        return None
    return number.quantize(Decimal("0.01"))


def _link_for(building=None, premise=None):
    from delayu.models_uzhv import UzhvSaumiLink

    if premise is not None:
        link = UzhvSaumiLink.objects.filter(premise=premise, kind=UzhvSaumiLink.Kind.PREMISE).first()
        if link is not None:
            return link
        building = premise.building
    if building is not None:
        return UzhvSaumiLink.objects.filter(building=building, kind=UzhvSaumiLink.Kind.BUILDING).first()
    return None


def queue_package(
    *,
    kind,
    source_module,
    source_id,
    building=None,
    premise=None,
    happened_on=None,
    decision_number="",
    file_title="",
    status_text="",
) -> str:
    """Ставит пакет услуги. Правка полей карточки пакет не создаёт."""
    from datetime import date, datetime

    from delayu.models_uzhv import UzhvSaumiPackage

    record = package_record(
        kind,
        source_module,
        str(source_id),
        happened_on="" if happened_on is None else str(happened_on),
        decision_number=decision_number or "",
        file_title=file_title or "",
        status_text=status_text or "",
    )
    if premise is not None:
        building = premise.building
    if building is None:
        return "unlinked"
    ensure_saumi_storage()
    link = _link_for(building, premise)
    on_date = happened_on
    if isinstance(on_date, datetime):
        on_date = on_date.date()
    if isinstance(on_date, str) and on_date:
        try:
            on_date = date.fromisoformat(on_date[:10])
        except ValueError:
            on_date = None
    if not isinstance(on_date, date):
        on_date = None
    pending = UzhvSaumiPackage.objects.filter(
        subsystem_id=building.subsystem_id,
        source_module=source_module,
        source_id=str(source_id),
        kind=kind,
        sent_at__isnull=True,
    ).first()
    values = {
        "link": link,
        "building": building,
        "premise": premise,
        "happened_on": on_date,
        "decision_number": record["decision_number"][:128],
        "file_title": record["file_title"][:255],
        "status_text": record["status_text"][:255],
        "payload": record,
        "unlinked": link is None,
    }
    if pending is None:
        UzhvSaumiPackage.objects.create(
            subsystem_id=building.subsystem_id,
            kind=kind,
            source_module=source_module,
            source_id=str(source_id),
            **values,
        )
    else:
        for field, value in values.items():
            setattr(pending, field, value)
        pending.save()
    return "unlinked" if link is None else "queued"


def receive_inspection(inspection) -> None:
    building = getattr(inspection, "building", None)
    if building is None:
        return
    write_fund_event(
        building,
        kind="inspection",
        title="Проверка " + (inspection.inspection_number or str(inspection.pk)),
        source_module="inspection",
        source_id=inspection.pk,
    )


def receive_prescription(prescription) -> None:
    inspection = getattr(prescription, "inspection", None)
    building = getattr(inspection, "building", None) if inspection is not None else None
    if building is None:
        return
    write_fund_event(
        building,
        kind="prescription",
        title="Предписание " + (prescription.prescription_number or str(prescription.pk)),
        source_module="prescription",
        source_id=prescription.pk,
    )


def receive_court_case(case) -> None:
    from delayu.models_uzhv import MunicipalBuilding
    from delayu.services.uzhv_address import parse_house_address

    building = case.building
    if building is None and case.check_address:
        parsed = parse_house_address(case.check_address)
        matches = list(
            MunicipalBuilding.objects.filter(subsystem_id=case.subsystem_id, address_key=parsed.key)[:2]
        )
        if len(matches) == 1:
            building = matches[0]
            case.building = building
            case.save(update_fields=["building"])
    if building is None and case.premise_id:
        building = case.premise.building
    if building is None:
        return
    write_fund_event(
        building,
        kind="court",
        title="Судебное дело " + (case.case_number or str(case.pk)),
        source_module="court",
        source_id=case.pk,
        premise=case.premise,
    )
    kind = housing_package_kind(getattr(case, "housing_effect", "") or "")
    if kind:
        queue_package(
            kind=kind,
            source_module="court",
            source_id=case.pk,
            building=building,
            premise=case.premise,
            happened_on=case.next_hearing_date,
            decision_number=case.case_number or "",
            status_text=case.get_housing_effect_display() if hasattr(case, "get_housing_effect_display") else kind,
        )


def receive_hire_status(contract) -> None:
    premise = getattr(contract, "premise", None)
    if premise is None:
        return
    receive_occupancy(premise)
    status = "Найм действует" if contract.is_active else "Найм закрыт"
    write_fund_event(
        premise.building,
        kind="contract",
        title=status + " " + (contract.contract_number or str(contract.pk)),
        source_module="hire",
        source_id=contract.pk,
        premise=premise,
    )
    queue_package(
        kind="hire_status",
        source_module="hire",
        source_id=contract.pk,
        premise=premise,
        happened_on=contract.signed_at,
        decision_number=contract.contract_number or "",
        status_text=status,
    )


def receive_privatization_result(contract) -> str:
    if contract is None:
        return "unlinked"
    receive_occupancy(getattr(contract, "premise", None))
    premise = getattr(contract, "premise", None)
    if premise is None:
        return "unlinked"
    ensure_premise_link(premise)
    file_title = ""
    if getattr(contract, "pk", None):
        attachment = contract.attachments.order_by("-uploaded_at").first()
        if attachment is not None:
            file_title = (attachment.title or "").strip()
    write_fund_event(
        premise.building,
        kind="privatization",
        title="Приватизация " + (contract.contract_number or str(contract.pk)),
        source_module="privatization",
        source_id=contract.pk,
        premise=premise,
    )
    if contract.application_status != getattr(contract, "ApplicationStatus", None) and str(
        getattr(contract, "application_status", "")
    ) not in ("contract", "CONTRACT"):
        from delayu.models_uzhv import HousingContract

        if contract.application_status != HousingContract.ApplicationStatus.CONTRACT:
            return "recorded"
    return queue_package(
        kind="privatization_result",
        source_module="privatization",
        source_id=contract.pk,
        premise=premise,
        happened_on=contract.contract_on or contract.result_on,
        decision_number=contract.contract_requisites or contract.contract_number or "",
        file_title=file_title,
        status_text="Положительное решение",
    )


def receive_queue_case(case) -> None:
    premise = getattr(case, "provided_premise", None)
    if premise is None:
        return
    kind = queue_package_kind(case.status)
    if not kind:
        return
    title = "Снятие с учёта" if kind == "accounting_stop" else "Жильё предоставлено"
    write_fund_event(
        premise.building,
        kind="queue",
        title=title,
        source_module="queue",
        source_id=case.pk,
        premise=premise,
    )
    queue_package(
        kind=kind,
        source_module="queue",
        source_id=case.pk,
        premise=premise,
        happened_on=case.removed_at if kind == "accounting_stop" else case.registered_at,
        decision_number=case.case_number or "",
        status_text=title,
    )


def receive_appeal(appeal) -> None:
    building = appeal.building
    premise = appeal.premise
    if premise is not None and building is None:
        building = premise.building
    if building is None:
        return
    write_fund_event(
        building,
        kind="appeal",
        title="Обращение " + (appeal.appeal_number or str(appeal.pk)),
        source_module="appeal",
        source_id=appeal.pk,
        premise=premise,
    )
    kind = housing_package_kind(getattr(appeal, "housing_effect", "") or "")
    if kind:
        queue_package(
            kind=kind,
            source_module="appeal",
            source_id=appeal.pk,
            building=building,
            premise=premise,
            happened_on=appeal.answered_at or appeal.received_at,
            decision_number=appeal.appeal_number or "",
            status_text=appeal.get_housing_effect_display() if hasattr(appeal, "get_housing_effect_display") else kind,
        )


def receive_orphan(record) -> None:
    premise = getattr(record, "assigned_premise", None)
    if premise is None:
        return
    write_fund_event(
        premise.building,
        kind="orphan",
        title="Назначение жилья детям-сиротам",
        source_module="orphan",
        source_id=record.pk,
        premise=premise,
    )
    queue_package(
        kind="occupancy_status",
        source_module="orphan",
        source_id=record.pk,
        premise=premise,
        decision_number=record.mintrud_decision_number or "",
        status_text="Жильё назначено",
    )


def receive_unfit(premise) -> None:
    if premise is None or not premise.unfit_for_living:
        return
    write_fund_event(
        premise.building,
        kind="unfit",
        title="Решение о непригодности",
        source_module="unfit",
        source_id=premise.pk,
        premise=premise,
    )
    queue_package(
        kind="unfit_decision",
        source_module="unfit",
        source_id=premise.pk,
        premise=premise,
        happened_on=premise.unfit_decision_at,
        decision_number=premise.unfit_decision_ref or "",
        status_text="Непригодно для проживания",
    )


def receive_account(account) -> None:
    premise = getattr(account, "premise", None)
    if premise is None:
        return
    write_fund_event(
        premise.building,
        kind="account",
        title="Лицевой счёт открыт",
        source_module="account",
        source_id=account.pk,
        premise=premise,
    )


def receive_document(building, document) -> None:
    if building is None or document is None:
        return
    write_fund_event(
        building,
        kind="document",
        title="Документ " + (getattr(document, "act_number", "") or str(document.pk)),
        source_module="document",
        source_id=document.pk,
    )


def receive_interagency(request_row) -> None:
    case = getattr(request_row, "housing_case", None)
    premise = getattr(case, "provided_premise", None) if case is not None else None
    if premise is None:
        return
    write_fund_event(
        premise.building,
        kind="interagency",
        title="Межведомственный запрос " + (request_row.request_number or str(request_row.pk)),
        source_module="interagency",
        source_id=request_row.pk,
        premise=premise,
    )


def match_queue_rows(subsystem, *, page=1, query="") -> dict:
    from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise, UzhvSaumiMatch

    rows = UzhvSaumiMatch.objects.filter(subsystem=subsystem, resolution="")
    text = " ".join((query or "").split())
    if text:
        rows = rows.filter(Q_match(text))
    total = rows.count()
    start, end = match_page_bounds(page, 40, total)
    page_rows = list(rows.order_by("kind", "id")[start:end])
    building_ids = []
    for row in page_rows:
        for item in row.candidate_ids or []:
            building_ids.append(item)
    buildings = {
        item.pk: item
        for item in MunicipalBuilding.objects.filter(pk__in=building_ids or [0], subsystem=subsystem)
    }
    prepared = []
    for row in page_rows:
        candidates = []
        for item in row.candidate_ids or []:
            building = buildings.get(item)
            if building is not None:
                candidates.append({"id": building.pk, "address": building.address})
        prepared.append(
            {
                "pk": row.pk,
                "saumi_key": row.saumi_key,
                "kind": row.kind,
                "seen_address": row.seen_address,
                "reason": row.get_reason_display(),
                "candidates": candidates,
                "premises": list(
                    MunicipalPremise.objects.filter(building_id__in=[c["id"] for c in candidates] or [0])
                    .order_by("number")
                    .values("id", "number", "building_id")[:40]
                )
                if row.kind == "premise"
                else [],
            }
        )
    pages = max((total + 39) // 40, 1)
    return {
        "rows": prepared,
        "page": max(int(page or 1), 1),
        "pages": pages,
        "total": total,
        "query": text,
    }


def Q_match(text: str):
    from django.db.models import Q

    return Q(saumi_key__icontains=text) | Q(seen_address__icontains=text)


def apply_register_state(subsystem) -> dict:
    """Обновляет снимок текущего состояния уже связанных домов и квартир."""
    from delayu.models_uzhv import UzhvSaumiLink
    from delayu.services.uzhv_saumi_inbound import read_apartment_set, read_house_set

    houses = {row["saumi_key"]: row for row in read_house_set()}
    apartments = {row["saumi_key"]: row for row in read_apartment_set()}
    _attach_current_state(list(houses.values()))
    _attach_current_state(list(apartments.values()))
    updated = 0
    for link in UzhvSaumiLink.objects.filter(subsystem=subsystem, kind=UzhvSaumiLink.Kind.BUILDING):
        row = houses.get(link.saumi_key)
        if row is None:
            continue
        link.snapshot = _house_snapshot(row)
        link.closed_in_saumi = bool(row["closed"])
        link.save(update_fields=["snapshot", "closed_in_saumi"])
        updated += 1
    for link in UzhvSaumiLink.objects.filter(
        subsystem=subsystem, kind=UzhvSaumiLink.Kind.PREMISE
    ).select_related("premise"):
        row = apartments.get(link.saumi_key)
        if row is None:
            continue
        link.snapshot = _apartment_snapshot(row)
        link.closed_in_saumi = bool(row["closed"])
        link.save(update_fields=["snapshot", "closed_in_saumi"])
        _mark_unfit_from_saumi(link.premise, row)
        updated += 1
    return {"updated": updated}


def resolve_match(match, *, action, building_id=None, premise_id=None, address="", number="", reason="") -> str:
    from delayu.models_uzhv import MunicipalBuilding, MunicipalPremise, UzhvSaumiLink
    from delayu.services.uzhv_address import parse_house_address
    from delayu.services.uzhv_saumi import normalize_saumi_address
    from delayu.services.uzhv_saumi_inbound import address_is_parseable

    if action == "skip":
        if not (reason or "").strip():
            return "need_reason"
        match.resolution = "skipped"
        match.skip_reason = reason.strip()[:255]
        match.save(update_fields=["resolution", "skip_reason"])
        return "skipped"
    if action == "link":
        if match.kind == "premise":
            premise = MunicipalPremise.objects.filter(
                pk=premise_id, building__subsystem=match.subsystem
            ).select_related("building").first()
            if premise is None:
                return "need_premise"
            owner = UzhvSaumiLink.objects.filter(
                premise=premise, kind=UzhvSaumiLink.Kind.PREMISE
            ).exclude(saumi_key=match.saumi_key).first()
            if owner is not None:
                return "duplicate"
            UzhvSaumiLink.objects.update_or_create(
                subsystem=match.subsystem,
                kind=UzhvSaumiLink.Kind.PREMISE,
                saumi_key=match.saumi_key,
                defaults={
                    "building": premise.building,
                    "premise": premise,
                    "source_table": "BUILDINGS",
                    "seen_address": match.seen_address,
                },
            )
            match.resolution = "linked"
            match.building = premise.building
            match.premise = premise
            match.save(update_fields=["resolution", "building", "premise"])
            return "linked"
        building = MunicipalBuilding.objects.filter(pk=building_id, subsystem=match.subsystem).first()
        if building is None:
            return "missing"
        UzhvSaumiLink.objects.update_or_create(
            subsystem=match.subsystem,
            kind=UzhvSaumiLink.Kind.BUILDING,
            saumi_key=match.saumi_key,
            defaults={
                "building": building,
                "source_table": "BUILDINGS",
                "seen_address": match.seen_address,
            },
        )
        match.resolution = "linked"
        match.building = building
        match.save(update_fields=["resolution", "building"])
        _link_apartments_for_houses(match.subsystem, {match.saumi_key: building.pk})
        return "linked"
    if action == "create":
        if match.kind == "premise":
            building = MunicipalBuilding.objects.filter(pk=building_id, subsystem=match.subsystem).first()
            apartment = (number or match.seen_address or "").strip()
            if building is None or not apartment or len(apartment) > 32:
                return "need_premise"
            if MunicipalPremise.objects.filter(building=building, number__iexact=apartment).exists():
                return "collision"
            premise = MunicipalPremise.objects.create(building=building, number=apartment)
            UzhvSaumiLink.objects.create(
                subsystem=match.subsystem,
                kind=UzhvSaumiLink.Kind.PREMISE,
                saumi_key=match.saumi_key,
                source_table="BUILDINGS",
                building=building,
                premise=premise,
                seen_address=apartment[:500],
            )
            match.resolution = "created"
            match.building = building
            match.premise = premise
            match.save(update_fields=["resolution", "building", "premise"])
            return "created"
        if not address_is_parseable(address):
            return "bad_address"
        parsed = parse_house_address(normalize_saumi_address(address))
        if MunicipalBuilding.objects.filter(subsystem=match.subsystem, address_key=parsed.key).exists():
            return "collision"
        building = MunicipalBuilding.objects.create(subsystem=match.subsystem, address=address[:500])
        UzhvSaumiLink.objects.create(
            subsystem=match.subsystem,
            kind=UzhvSaumiLink.Kind.BUILDING,
            saumi_key=match.saumi_key,
            source_table="BUILDINGS",
            building=building,
            seen_address=address[:500],
        )
        match.resolution = "created"
        match.building = building
        match.save(update_fields=["resolution", "building"])
        _link_apartments_for_houses(match.subsystem, {match.saumi_key: building.pk})
        return "created"
    return "unknown"

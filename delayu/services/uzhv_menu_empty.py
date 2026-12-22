"""Пустые модули УЖВ в меню: бледный пункт и место внизу списка."""

from __future__ import annotations


RECORD_URLS = (
    "uzhv-cases",
    "uzhv-young-families",
    "uzhv-orphans",
    "uzhv-interagency",
    "uzhv-citizens",
    "uzhv-fund",
    "uzhv-fund-okrug",
    "uzhv-personal-accounts",
    "uzhv-private-premises",
    "uzhv-inspections",
    "uzhv-inspection-plans",
    "uzhv-inspection-orders",
    "uzhv-enforcement",
    "uzhv-prescriptions",
    "uzhv-admin-protocols",
    "uzhv-court-cases",
    "uzhv-resettlement",
    "uzhv-resettlement-decrees",
    "uzhv-reconstruction",
    "uzhv-unfit-premises",
    "uzhv-contracts",
    "uzhv-contract-visits",
    "uzhv-contract-privatization",
    "uzhv-contract-links",
    "uzhv-contract-mfc",
    "uzhv-documents",
    "uzhv-appeals",
)


def _exists(qs) -> bool:
    return qs.exists()


def empty_uzhv_urls(subsystem) -> set[str]:
    from django.db.models import Q

    from delayu.models_uzhv import (
        HousingAdminProtocol,
        HousingAppeal,
        HousingCitizen,
        HousingContract,
        HousingContractVisit,
        HousingCourtCase,
        HousingEnforcementProceeding,
        HousingInspection,
        HousingInspectionOrder,
        HousingInspectionPlan,
        HousingInteragencyRequest,
        HousingOkrugRegisterRow,
        HousingPersonalAccount,
        HousingPrescription,
        HousingQueueCase,
        MunicipalBuilding,
        MunicipalPremise,
        OrphanHousingRecord,
        PrivateManagedPremise,
        UzhvMpaDocument,
    )
    from delayu.services.uzhv_mpa import emergency_decree_groups

    empty: set[str] = set()
    checks = {
        "uzhv-cases": HousingQueueCase.objects.filter(subsystem=subsystem),
        "uzhv-young-families": HousingQueueCase.objects.filter(
            subsystem=subsystem, category=HousingQueueCase.Category.YOUNG_FAMILY
        ),
        "uzhv-orphans": OrphanHousingRecord.objects.filter(case__subsystem=subsystem),
        "uzhv-interagency": HousingInteragencyRequest.objects.filter(subsystem=subsystem),
        "uzhv-citizens": HousingCitizen.objects.filter(subsystem=subsystem),
        "uzhv-fund": MunicipalBuilding.objects.filter(subsystem=subsystem),
        "uzhv-fund-okrug": HousingOkrugRegisterRow.objects.filter(subsystem=subsystem),
        "uzhv-personal-accounts": HousingPersonalAccount.objects.filter(subsystem=subsystem),
        "uzhv-private-premises": PrivateManagedPremise.objects.filter(subsystem=subsystem),
        "uzhv-inspections": HousingInspection.objects.filter(subsystem=subsystem),
        "uzhv-inspection-plans": HousingInspectionPlan.objects.filter(subsystem=subsystem),
        "uzhv-inspection-orders": HousingInspectionOrder.objects.filter(subsystem=subsystem),
        "uzhv-enforcement": HousingEnforcementProceeding.objects.filter(subsystem=subsystem),
        "uzhv-prescriptions": HousingPrescription.objects.filter(inspection__subsystem=subsystem),
        "uzhv-admin-protocols": HousingAdminProtocol.objects.filter(inspection__subsystem=subsystem),
        "uzhv-court-cases": HousingCourtCase.objects.filter(subsystem=subsystem),
        "uzhv-resettlement": MunicipalBuilding.objects.filter(subsystem=subsystem).filter(
            Q(in_resettlement_program=True)
            | Q(condition=MunicipalBuilding.Condition.EMERGENCY)
            | Q(condition=MunicipalBuilding.Condition.RENOVATION)
        ),
        "uzhv-reconstruction": MunicipalBuilding.objects.filter(
            subsystem=subsystem, in_reconstruction_zone=True
        ),
        "uzhv-unfit-premises": MunicipalPremise.objects.filter(
            building__subsystem=subsystem, unfit_for_living=True
        ),
        "uzhv-contracts": HousingContract.objects.filter(subsystem=subsystem),
        "uzhv-contract-visits": HousingContractVisit.objects.filter(subsystem=subsystem),
        "uzhv-contract-privatization": HousingContract.objects.filter(
            subsystem=subsystem,
            contract_type=HousingContract.ContractType.PRIVATIZATION,
        ).exclude(notes__startswith="dogovor1:"),
        "uzhv-contract-links": HousingContract.objects.filter(subsystem=subsystem),
        "uzhv-contract-mfc": HousingContract.objects.filter(subsystem=subsystem).exclude(mfc_number=""),
        "uzhv-documents": UzhvMpaDocument.objects.filter(subsystem=subsystem),
        "uzhv-appeals": HousingAppeal.objects.filter(subsystem=subsystem),
    }
    for url_name, qs in checks.items():
        if not _exists(qs):
            empty.add(url_name)
    if "uzhv-orphans" in empty and HousingQueueCase.objects.filter(
        subsystem=subsystem, category=HousingQueueCase.Category.ORPHAN
    ).exists():
        empty.discard("uzhv-orphans")
    if not emergency_decree_groups(subsystem):
        empty.add("uzhv-resettlement-decrees")
    return empty


def _with_empty_class(item: dict) -> dict:
    row = dict(item)
    current = (row.get("menu_li_class") or "").strip()
    if "menu-item--empty" not in current.split():
        row["menu_li_class"] = (current + " menu-item--empty").strip()
    return row


def reorder_empty_uzhv_menu(menu: list, subsystem) -> list:
    if subsystem is None or getattr(subsystem, "industry_template", "") != "uzhv":
        return menu
    empty_urls = empty_uzhv_urls(subsystem)
    if not empty_urls:
        return menu
    out: list = []
    index = 0
    while index < len(menu):
        entry = menu[index]
        if "menu_header" not in entry:
            out.append(entry)
            index += 1
            continue
        header = entry
        items = []
        index += 1
        while index < len(menu) and "menu_header" not in menu[index]:
            items.append(menu[index])
            index += 1
        if "УЖВ" in (header.get("menu_header") or ""):
            filled = []
            empty = []
            for item in items:
                if item.get("url") in empty_urls:
                    empty.append(_with_empty_class(item))
                else:
                    filled.append(item)
            items = filled + empty
        out.append(header)
        out.extend(items)
    return out

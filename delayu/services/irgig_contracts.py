"""Сводка и карточка договоров КРТ для контура архитектуры края."""

from delayu.models_irgig import IrgigKrtContract

STAGE_ORDER = [code for code, _label in IrgigKrtContract.Stage.choices]
BEFORE_CONTRACT = {
    IrgigKrtContract.Stage.INTAKE,
    IrgigKrtContract.Stage.NOTE,
    IrgigKrtContract.Stage.AGENCIES,
    IrgigKrtContract.Stage.WG,
}
DOCUMENTS = (
    ("Заявление и концепция", IrgigKrtContract.Stage.INTAKE),
    ("Аналитическая записка", IrgigKrtContract.Stage.NOTE),
    ("Сводное заключение", IrgigKrtContract.Stage.AGENCIES),
    ("Протокол рабочей группы", IrgigKrtContract.Stage.WG),
    ("Договор", IrgigKrtContract.Stage.CONTRACT),
    ("ДПТ", IrgigKrtContract.Stage.DPT),
    ("Доп. соглашение", IrgigKrtContract.Stage.ADDENDUM),
)
RISK_RANK = {
    IrgigKrtContract.Risk.LATE: 0,
    IrgigKrtContract.Risk.SOON: 1,
    IrgigKrtContract.Risk.OK: 2,
}


def _num(value):
    return f"{int(value):,}".replace(",", " ")


def _ha(value):
    return f"{value:.1f}".replace(".", ",")


def stage_index(stage):
    try:
        return STAGE_ORDER.index(stage)
    except ValueError:
        return 0


def apply_filter(queryset, key):
    if key == "before":
        return queryset.filter(signed_on__isnull=True)
    if key == "signed":
        return queryset.filter(signed_on__isnull=False)
    if key == "late":
        return queryset.filter(risk=IrgigKrtContract.Risk.LATE)
    if key == "dpt":
        return queryset.filter(stage=IrgigKrtContract.Stage.DPT)
    return queryset


def summary(queryset):
    rows = list(queryset)
    stage_counts = []
    highest = max((sum(1 for row in rows if row.stage == code) for code, _label in IrgigKrtContract.Stage.choices), default=1) or 1
    for code, label in IrgigKrtContract.Stage.choices:
        count = sum(1 for row in rows if row.stage == code)
        stage_counts.append({
            "code": code,
            "label": label,
            "count": count,
            "width": round(count / highest * 100),
        })
    municipalities = {}
    for row in rows:
        municipalities[row.municipality] = municipalities.get(row.municipality, 0) + 1
    top_mo = max(municipalities.values(), default=1) or 1
    places = [
        {"name": name, "count": count, "width": round(count / top_mo * 100)}
        for name, count in sorted(municipalities.items(), key=lambda item: (-item[1], item[0]))
    ]
    return {
        "total": len(rows),
        "before": sum(1 for row in rows if row.signed_on is None),
        "signed": sum(1 for row in rows if row.signed_on is not None),
        "late": sum(1 for row in rows if row.risk == IrgigKrtContract.Risk.LATE),
        "soon": sum(1 for row in rows if row.risk == IrgigKrtContract.Risk.SOON),
        "dpt": sum(1 for row in rows if row.stage == IrgigKrtContract.Stage.DPT),
        "addendum": sum(1 for row in rows if row.stage == IrgigKrtContract.Stage.ADDENDUM),
        "area": _ha(sum((row.area_ha for row in rows), start=0)),
        "housing": _num(sum(row.housing_m2 for row in rows)),
        "residents": _num(sum(row.residents for row in rows)),
        "green": _ha(sum((row.green_ha for row in rows), start=0)),
        "stages": stage_counts,
        "places": places,
    }


def queue_for(queryset, role_code):
    rows = list(queryset)
    if role_code == "arch_dept":
        rows = [row for row in rows if row.risk != IrgigKrtContract.Risk.OK]
    else:
        rows = [row for row in rows if row.stage != IrgigKrtContract.Stage.BUILD]
    rows.sort(key=lambda row: (RISK_RANK.get(row.risk, 9), stage_index(row.stage), row.number))
    return rows[:6]


def card_context(contract):
    current = stage_index(contract.stage)
    steps = []
    for index, (code, label) in enumerate(IrgigKrtContract.Stage.choices):
        if index < current:
            state = "done"
        elif index == current:
            state = "current"
        else:
            state = "wait"
        steps.append({"label": label, "state": state})
    documents = []
    for title, stage in DOCUMENTS:
        ready = current >= stage_index(stage) and (
            stage != IrgigKrtContract.Stage.CONTRACT or contract.signed_on or current > stage_index(stage)
        )
        if stage == IrgigKrtContract.Stage.CONTRACT and contract.stage == IrgigKrtContract.Stage.CONTRACT and not contract.signed_on:
            ready = False
        documents.append({"title": title, "ready": ready})
    return {
        "steps": steps,
        "documents": documents,
        "area": _ha(contract.area_ha),
        "housing": _num(contract.housing_m2),
        "residents": _num(contract.residents),
        "green": _ha(contract.green_ha),
        "signed": contract.signed_on.strftime("%d.%m.%Y") if contract.signed_on else "ещё нет",
    }

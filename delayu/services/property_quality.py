"""Качество данных контура (P11): дубли, ИНН, кадастровые номера, адреса ГАР, пробелы в карточках.

Проверки — правила; запускаются после каждой волны переноса из ПК SAUMI и по запросу.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Count
from django.urls import reverse

from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import LeaseContract
from delayu.services.property_egrn import valid_cadastral
from delayu.services.property_egrul import inn_checksum_ok

LIMIT_PER_CHECK = 500

CHECKS = {
    "subject_inn": ("Субъекты: ИНН не проходит контрольную сумму", "danger"),
    "subject_dup_inn": ("Субъекты: несколько записей с одним ИНН", "danger"),
    "subject_dup_name": ("Субъекты: совпадает наименование, ИНН пуст", "warning"),
    "subject_no_inn": ("Субъекты: юрлицо или ИП без ИНН", "warning"),
    "object_dup_cad": ("Объекты: один кадастровый номер у нескольких объектов", "danger"),
    "object_bad_cad": ("Объекты: кадастровый номер не по формату", "danger"),
    "object_no_address": ("Объекты недвижимости без адреса", "warning"),
    "object_no_gar": ("Объекты недвижимости без адреса ГАР", "secondary"),
    "object_no_area": ("Объекты недвижимости без площади", "warning"),
    "contract_no_objects": ("Действующие договоры без объектов", "danger"),
}


@dataclass
class Issue:
    check: str
    title: str
    value: str
    hint: str
    url: str

    @property
    def label(self) -> str:
        return CHECKS[self.check][0]

    @property
    def level(self) -> str:
        return CHECKS[self.check][1]


def _norm_name(name: str) -> str:
    name = (name or "").upper().replace("Ё", "Е")
    name = re.sub(r"ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ", "ООО", name)
    name = re.sub(r"ИНДИВИДУАЛЬНЫЙ ПРЕДПРИНИМАТЕЛЬ", "ИП", name)
    return " ".join(re.sub(r"[^\wА-Я]+", " ", name).split())


def _subj(s: PropertySubject) -> str:
    return reverse("property-subject-detail", args=[s.pk])


def _obj(o: PropertyObject) -> str:
    return reverse("property-object-detail", args=[o.pk])


def check(subsystem) -> list[Issue]:
    issues: list[Issue] = []
    subjects = PropertySubject.objects.filter(subsystem=subsystem, is_active=True)
    for s in subjects.exclude(inn="").order_by("name")[:20000]:
        if not inn_checksum_ok(s.inn):
            issues.append(Issue("subject_inn", s.name, s.inn, "Сверьте ИНН с ЕГРЮЛ / ЕГРИП (P10) и исправьте карточку", _subj(s)))
    dup_inn = (subjects.exclude(inn="").values("inn").annotate(n=Count("pk")).filter(n__gt=1).values_list("inn", flat=True))
    for inn in list(dup_inn)[:LIMIT_PER_CHECK]:
        group = list(subjects.filter(inn=inn).order_by("pk"))
        for s in group:
            issues.append(Issue("subject_dup_inn", s.name, f"ИНН {inn}, записей {len(group)}",
                                "Объедините записи: договоры и права перенесите на одну карточку", _subj(s)))
    names = defaultdict(list)
    for s in subjects.filter(inn="").exclude(kind=PropertySubject.Kind.PERSON):
        names[_norm_name(s.name)].append(s)
    for group in names.values():
        if len(group) > 1:
            for s in group:
                issues.append(Issue("subject_dup_name", s.name, f"записей {len(group)}", "Проверьте, не одно ли это лицо", _subj(s)))
    for s in subjects.filter(inn="", kind__in=(PropertySubject.Kind.LEGAL, PropertySubject.Kind.ENTREPRENEUR))[:LIMIT_PER_CHECK]:
        issues.append(Issue("subject_no_inn", s.name, s.get_kind_display(), "Без ИНН платежи не сопоставятся автоматически", _subj(s)))

    objects = PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
    realty = objects.filter(subsection__startswith="1.")
    dup_cad = (objects.exclude(cadastral_number="").values("cadastral_number").annotate(n=Count("pk"))
               .filter(n__gt=1).values_list("cadastral_number", flat=True))
    for cad in list(dup_cad)[:LIMIT_PER_CHECK]:
        group = list(objects.filter(cadastral_number=cad))
        for o in group:
            issues.append(Issue("object_dup_cad", f"{o.reg_number} {o.name}", cad,
                                "Проверьте, не дубль ли карточки; часть объекта оформляется как вложенный объект", _obj(o)))
    for o in objects.exclude(cadastral_number="")[:20000]:
        if not valid_cadastral(o.cadastral_number.strip()):
            issues.append(Issue("object_bad_cad", f"{o.reg_number} {o.name}", o.cadastral_number,
                                "Формат: 23:43:0000000:000", _obj(o)))
    for o in realty.filter(address="")[:LIMIT_PER_CHECK]:
        issues.append(Issue("object_no_address", f"{o.reg_number} {o.name}", "—", "Укажите адрес по ГАР", _obj(o)))
    for o in realty.exclude(address="").filter(gar_guid="")[:LIMIT_PER_CHECK]:
        issues.append(Issue("object_no_gar", f"{o.reg_number} {o.name}", o.address[:120],
                            "Подберите адрес в справочнике ГАР в карточке объекта", _obj(o)))
    for o in realty.filter(area__isnull=True).exclude(kind__in=("structure",))[:LIMIT_PER_CHECK]:
        issues.append(Issue("object_no_area", f"{o.reg_number} {o.name}", o.get_kind_display(),
                            "Внесите площадь по выписке ЕГРН", _obj(o)))
    for c in (LeaseContract.objects.filter(subsystem=subsystem, status="active").annotate(n=Count("items"))
              .filter(n=0).select_related("tenant")[:LIMIT_PER_CHECK]):
        issues.append(Issue("contract_no_objects", f"Договор № {c.number}", c.tenant.name,
                            "Привяжите объект: без него договор не попадёт в перечни и на карту",
                            reverse("property-contract-detail", args=[c.pk])))
    return issues


def summary(issues: list[Issue]) -> list[dict]:
    counts = defaultdict(int)
    for i in issues:
        counts[i.check] += 1
    return [{"code": code, "label": label, "level": level, "count": counts.get(code, 0)}
            for code, (label, level) in CHECKS.items()]

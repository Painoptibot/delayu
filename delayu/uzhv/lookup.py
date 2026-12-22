"""Поиск граждан и учётных дел для полей мастера (без выгрузки всего реестра в страницу)."""

import re

from django.db.models import Q
from django.http import JsonResponse
from django.views import View

from delayu.models_uzhv import HousingCitizen, HousingQueueCase, MunicipalBuilding, MunicipalPremise
from delayu.services.access import user_can
from delayu.uzhv.base import UzhvSubsystemMixin


class UzhvLookupView(UzhvSubsystemMixin, View):
    def get(self, request):
        if not (
            user_can(request.user, "U01", "view")
            or user_can(request.user, "U02", "view")
            or user_can(request.user, "M22", "view")
            or user_can(request.user, "M24", "view")
        ):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Нет доступа к поиску")

        kind = (request.GET.get("kind") or "").strip()
        query = " ".join((request.GET.get("q") or "").split())
        if len(query) < 2 or kind not in ("citizen", "case", "premise", "building"):
            return JsonResponse({"results": []})

        subsystem = self.get_subsystem()
        tokens = query.split()[:4]
        if kind == "citizen":
            results = _citizens(subsystem, tokens)
        elif kind == "premise":
            results = _premises(subsystem, query)
        elif kind == "building":
            results = _buildings(subsystem, tokens)
        else:
            results = _cases(subsystem, tokens)
        return JsonResponse({"results": results})


def _citizens(subsystem, tokens):
    qs = HousingCitizen.objects.filter(subsystem=subsystem)
    for token in tokens:
        qs = qs.filter(
            Q(last_name__icontains=token)
            | Q(first_name__icontains=token)
            | Q(middle_name__icontains=token)
            | Q(snils__icontains=token)
        )
    rows = []
    for citizen in qs.order_by("last_name", "first_name", "pk")[:20]:
        text = citizen.full_name
        if citizen.snils:
            text = f"{text} · СНИЛС {citizen.snils}"
        rows.append({
            "id": citizen.pk,
            "text": text,
            "last_name": citizen.last_name,
            "first_name": citizen.first_name,
            "middle_name": citizen.middle_name,
        })
    return rows


def _buildings(subsystem, tokens):
    qs = MunicipalBuilding.objects.filter(subsystem=subsystem)
    for token in tokens:
        qs = qs.filter(address__icontains=token)
    return [{"id": row.pk, "text": row.address} for row in qs.order_by("address", "pk")[:20]]


_PREMISE_NOISE = {
    "ул", "улица", "пер", "переулок", "пр", "проезд", "проспект", "пр-т",
    "д", "дом", "кв", "квартира", "пом", "помещение", "корп", "корпус",
    "лит", "литер", "литера", "округ", "г", "город",
    "карасунский", "прикубанский", "западный", "центральный", "краснодар",
}


def premise_landmarks(query: str) -> list[str]:
    """Улица, дом и квартира из любой подписи адреса. «ул.» и «д.» не занимают место в поиске."""
    text = re.sub(r"[,.;:]+", " ", query or "")
    words = []
    for raw in text.split():
        word = raw.strip(".,;:\"'«»()").strip()
        if not word:
            continue
        if word.lower().replace("ё", "е") in _PREMISE_NOISE:
            continue
        if word not in words:
            words.append(word)
    return words[:8]


def premise_q(query: str, address: str = "building__address", number: str = "number") -> Q:
    """Все ориентиры сразу: улица и дом и квартира, в любом порядке и с «ул.», «д.», «кв.»."""
    words = premise_landmarks(query)
    if not words:
        return Q(pk__in=[])
    clause = Q()
    started = False
    for word in words:
        part = Q(**{f"{address}__icontains": word}) | Q(**{f"{number}__icontains": word})
        clause = part if not started else clause & part
        started = True
    return clause


def _premises(subsystem, query):
    words = premise_landmarks(query)
    if not words:
        return []
    qs = MunicipalPremise.objects.filter(building__subsystem=subsystem).select_related("building")
    qs = qs.filter(premise_q(query))
    rows = []
    for premise in qs.order_by("building__address", "number", "pk")[:20]:
        rows.append({
            "id": premise.pk,
            "text": f"{premise.building.address}, пом. {premise.number}",
        })
    return rows


def _cases(subsystem, tokens):
    qs = HousingQueueCase.objects.filter(subsystem=subsystem).select_related("citizen")
    for token in tokens:
        qs = qs.filter(
            Q(case_number__icontains=token)
            | Q(citizen__last_name__icontains=token)
            | Q(citizen__first_name__icontains=token)
            | Q(citizen__middle_name__icontains=token)
        )
    rows = []
    for case in qs.order_by("case_number", "pk")[:20]:
        citizen = case.citizen.full_name if case.citizen_id else ""
        text = case.case_number if not citizen else f"{case.case_number} — {citizen}"
        rows.append({"id": case.pk, "text": text})
    return rows

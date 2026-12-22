"""Экраны АИС УЖВ: жилфонд, счета и помещения."""

import csv
import json
import re
from io import StringIO
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.db.models import Count, F, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import ListView, TemplateView
from delayu.forms_uzhv import (
    HousingPersonalAccountForm,
    HousingPersonalAccountMemberForm,
    PrivateManagedPremiseForm,
    MunicipalBuildingForm,
    MunicipalPremiseForm,
    HousingOkrugRegisterForm,
)
from delayu.mixins import ModulePermissionMixin
from delayu.models_uzhv import (
    HousingOkrugRegisterRow,
    HousingPersonalAccount,
    HousingPersonalAccountMember,
    PrivateManagedPremise,
    MunicipalBuilding,
    MunicipalPremise,
)
from delayu.services.access import user_can
from delayu.services.uzhv_map import map_block
from delayu.services.uzhv_documents import render_personal_account_document, text_to_docx_bytes
from delayu.services.uzhv_personal_account import ensure_personal_account, record_account_history
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvBuildingModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        building = get_object_or_404(MunicipalBuilding, pk=pk, subsystem=sub)
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import can_open_fund_card, fund_card_is_limited

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if not can_open_fund_card(role_code, building):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        premises = sorted_premises(building.premises.all())
        from delayu.services.uzhv_timeline import build_building_timeline
        from delayu.services.uzhv_map import building_map_point, map_center_for_points
        from delayu.services.uzhv_saumi import (
            building_saumi_link,
            building_saumi_views,
            saumi_brief_rows,
            saumi_presentation,
        )
        from delayu.services.uzhv_timeline import saumi_history_rows

        saumi = building_saumi_link(building)
        map_pt = building_map_point(building)
        map_points = [map_pt] if map_pt else []
        center = map_center_for_points(map_points)
        snapshot = (saumi.snapshot or {}) if saumi else {}
        return render(
            request,
            "platform/uzhv/_building_modal.html",
            {
                "building": building,
                "saumi": saumi,
                "saumi_view": saumi_presentation(saumi),
                "saumi_views": building_saumi_views(building),
                "saumi_brief": saumi_brief_rows(snapshot),
                "saumi_key": saumi.saumi_key if saumi else "",
                "saumi_closed": bool(saumi and saumi.closed_in_saumi),
                "saumi_unfit": snapshot.get("Не проживать") == "да",
                "saumi_history": saumi_history_rows(building, limit=8),
                "saumi_dump_date": "08.12.2026",
                "premises": premises,
                "premise_total": len(premises),
                "premise_free": building.premises.filter(
                    status=MunicipalPremise.Status.FREE
                ).count(),
                "can_change": _can(request.user, "change") and not fund_card_is_limited(role_code),
                "hide_personal": fund_card_is_limited(role_code),
                "timeline": build_building_timeline(building, request=request),
                "map_points": map_points,
                "map_points_json": json.dumps(map_points),
                "map_center_json": json.dumps([center[0], center[1]]),
            },
        )


class UzhvPremiseModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        premise = get_object_or_404(
            MunicipalPremise.objects.select_related("building", "personal_account"),
            pk=pk,
            building__subsystem=sub,
        )
        from delayu.models_uzhv import UzhvSaumiLink
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import can_open_fund_card, fund_card_is_limited
        from delayu.services.uzhv_saumi import saumi_brief_rows, saumi_presentation
        from delayu.services.uzhv_timeline import saumi_history_rows

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if not can_open_fund_card(role_code, premise.building, premise):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        limited = fund_card_is_limited(role_code)
        link = UzhvSaumiLink.objects.filter(premise=premise, kind=UzhvSaumiLink.Kind.PREMISE).first()
        snapshot = (link.snapshot or {}) if link else {}
        neighbors = premise_neighbors(premise)
        return render(
            request,
            "platform/uzhv/_premise_modal.html",
            {
                "premise": premise,
                "building": premise.building,
                "saumi": link,
                "saumi_view": saumi_presentation(link),
                "saumi_brief": saumi_brief_rows(snapshot, apartment=True),
                "saumi_key": link.saumi_key if link else "",
                "saumi_closed": bool(link and link.closed_in_saumi),
                "saumi_unfit": snapshot.get("Не проживать") == "да",
                "saumi_history": saumi_history_rows(premise.building, premise, limit=8),
                "hide_personal": limited,
                "can_change": _can(request.user, "change") and not limited,
                "saumi_floor": snapshot.get("Этаж") or "",
                "saumi_living": snapshot.get("Жилая площадь, м²") or "",
                "premise_contracts": _premise_contract_rows(premise, limited),
                "prev_premise": neighbors[0],
                "next_premise": neighbors[1],
                "from_fund": request.GET.get("from") == "fund",
            },
        )

def fund_words(query):
    words = []
    for part in (query or "").replace(",", " ").split():
        word = part.strip(".,;:")
        if word:
            words.append(word)
    return words[:8]


FUND_PAGE_SIZES = (20, 50, 100)
FUND_LIST_SESSION = "uzhv_fund_list_query"
FUND_SORTS = {
    "address": "address",
    "-address": "-address",
    "floors": "floors",
    "-floors": "-floors",
    "year": "year_built",
    "-year": "-year_built",
    "area": "total_area_sqm",
    "-area": "-total_area_sqm",
    "premises": "premise_count",
    "-premises": "-premise_count",
    "free": "free_count",
    "-free": "-free_count",
}


def premise_sort_key(number):
    text = str(number or "")
    parts = re.split(r"(\d+)", text)
    key = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part.lower()))
    return key


def sorted_premises(rows):
    return sorted(list(rows), key=lambda item: premise_sort_key(getattr(item, "number", "")))


def premise_neighbors(premise):
    rows = sorted_premises(premise.building.premises.all())
    ids = [item.pk for item in rows]
    try:
        idx = ids.index(premise.pk)
    except ValueError:
        return None, None
    prev_row = rows[idx - 1] if idx > 0 else None
    next_row = rows[idx + 1] if idx + 1 < len(rows) else None
    return prev_row, next_row


def _premise_contract_rows(premise, limited):
    from delayu.services.uzhv_contract_desk import premise_contracts

    rows = []
    for contract in premise_contracts(premise)[:8]:
        rows.append(
            {
                "pk": contract.pk,
                "number": contract.contract_number,
                "citizen": "скрыт" if limited else getattr(contract.citizen, "full_name", ""),
                "signed_at": contract.signed_at,
                "active": contract.is_active,
            }
        )
    return rows


def fund_list_back_url(request):
    saved = ""
    if request is not None:
        saved = request.session.get(FUND_LIST_SESSION) or ""
    base = reverse("uzhv-fund")
    return f"{base}?{saved}" if saved else base


def remember_fund_list_query(request):
    params = request.GET.copy()
    params.pop("open", None)
    request.session[FUND_LIST_SESSION] = params.urlencode()


def filter_fund_query(qs, query):
    """Каждое слово ищется отдельно: между «Фадеева» и «429/3» в адресе есть «д.»."""
    from delayu.models_uzhv import UzhvSaumiLink

    for word in fund_words(query):
        ids = set(
            qs.filter(
                Q(address__icontains=word)
                | Q(cadastral_number__icontains=word)
                | Q(fias_id__icontains=word)
            ).values_list("pk", flat=True)
        )
        ids.update(
            UzhvSaumiLink.objects.filter(
                kind=UzhvSaumiLink.Kind.BUILDING,
                saumi_key__icontains=word,
            ).values_list("building_id", flat=True)
        )
        ids.update(
            MunicipalPremise.objects.filter(
                Q(number__icontains=word) | Q(personal_account__account_number__icontains=word)
            ).values_list("building_id", flat=True)
        )
        ids.update(
            UzhvSaumiLink.objects.filter(
                kind=UzhvSaumiLink.Kind.PREMISE,
                saumi_key__icontains=word,
            ).values_list("premise__building_id", flat=True)
        )
        ids.discard(None)
        qs = qs.filter(pk__in=ids or [0])
    return qs


def apply_fund_list_filters(qs, request):
    from delayu.models_uzhv import UzhvSaumiLink

    q = (request.GET.get("q") or "").strip()
    if q:
        qs = filter_fund_query(qs, q)
    condition = request.GET.get("condition")
    if condition in dict(MunicipalBuilding.Condition.choices):
        qs = qs.filter(condition=condition)
    if request.GET.get("resettlement") == "1":
        qs = qs.filter(in_resettlement_program=True)
    if request.GET.get("free") == "1":
        qs = qs.filter(free_count__gt=0)
    gap = (request.GET.get("gap") or "").strip()
    if gap == "coords":
        qs = qs.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True))
    elif gap == "cadastral":
        qs = qs.filter(Q(cadastral_number="") | Q(cadastral_number__isnull=True))
    elif gap == "saumi":
        linked = UzhvSaumiLink.objects.filter(
            kind=UzhvSaumiLink.Kind.BUILDING,
            building_id__isnull=False,
        ).values("building_id")
        qs = qs.exclude(pk__in=linked)
    elif gap == "unfit":
        unfit_ids = UzhvSaumiLink.objects.filter(
            kind=UzhvSaumiLink.Kind.BUILDING,
            snapshot__contains={"Не проживать": "да"},
        ).values("building_id")
        qs = qs.filter(pk__in=unfit_ids)
    elif gap == "emergency":
        qs = qs.filter(condition=MunicipalBuilding.Condition.EMERGENCY)
    return qs


def fund_list_order(request):
    sort = (request.GET.get("sort") or "address").strip()
    return FUND_SORTS.get(sort, "address")


def csv_response(filename, headers, rows):
    buffer = StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(headers)
    writer.writerows(rows)
    response = HttpResponse(buffer.getvalue().encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def fund_list_saumi_facts(links) -> dict:
    """Сводка связей САУМИ для строки списка жилфонда."""
    keys = []
    apartments = 0
    apartments_known = False
    closed = 0
    unfit = False
    for link in links:
        keys.append(str(getattr(link, "saumi_key", "") or ""))
        snapshot = getattr(link, "snapshot", None) or {}
        raw = str(snapshot.get("Квартир по САУМИ") or "").strip()
        if raw.isdigit():
            apartments += int(raw)
            apartments_known = True
        if getattr(link, "closed_in_saumi", False):
            closed += 1
        flag = str(snapshot.get("Не проживать") or "").strip().lower().replace("ё", "е")
        if flag in {"да", "y", "yes", "1", "true"}:
            unfit = True
    count = len(keys)
    if count == 0:
        label = "нет связи"
    elif count == 1:
        label = keys[0]
    elif count % 10 == 1 and count % 100 != 11:
        label = f"{count} дом"
    elif count % 10 in {2, 3, 4} and count % 100 not in {12, 13, 14}:
        label = f"{count} дома"
    else:
        label = f"{count} домов"
    return {
        "saumi_count": count,
        "saumi_apartments": apartments if apartments_known else None,
        "saumi_closed": closed,
        "saumi_unfit": unfit,
        "saumi_label": label,
    }


def attach_fund_list_saumi(buildings) -> None:
    from delayu.models_uzhv import UzhvSaumiLink
    from delayu.services.uzhv_saumi import ensure_saumi_storage

    ensure_saumi_storage()
    rows = list(buildings)
    ids = [building.pk for building in rows if getattr(building, "pk", None)]
    grouped = {pk: [] for pk in ids}
    if ids:
        for link in UzhvSaumiLink.objects.filter(
            building_id__in=ids,
            kind=UzhvSaumiLink.Kind.BUILDING,
        ).only("building_id", "saumi_key", "snapshot", "closed_in_saumi"):
            grouped.setdefault(link.building_id, []).append(link)
    linked_premises = {}
    if ids:
        linked_premises = dict(
            UzhvSaumiLink.objects.filter(
                building_id__in=ids,
                kind=UzhvSaumiLink.Kind.PREMISE,
            )
            .values("building_id")
            .annotate(n=Count("id"))
            .values_list("building_id", "n")
        )
    for building in rows:
        facts = fund_list_saumi_facts(grouped.get(building.pk, []))
        building.saumi_count = facts["saumi_count"]
        building.saumi_apartments = facts["saumi_apartments"]
        building.saumi_closed = facts["saumi_closed"]
        building.saumi_unfit = facts["saumi_unfit"]
        building.saumi_label = facts["saumi_label"]
        building.linked_premise_count = linked_premises.get(building.pk, 0)
        area = building.total_area_sqm
        building.list_area = None if area is None or area >= 999999 else area
        if facts["saumi_count"] and not getattr(building, "saumi_key", ""):
            building.saumi_key = grouped[building.pk][0].saumi_key


def housing_fund_queryset(subsystem):
    """Список жилфонда без соединения со всеми помещениями и без геокодирования."""
    from delayu.models_uzhv import UzhvSaumiLink
    from delayu.services.uzhv_saumi import ensure_saumi_storage

    ensure_saumi_storage()
    saumi_key = UzhvSaumiLink.objects.filter(
        building_id=OuterRef("pk"),
        kind=UzhvSaumiLink.Kind.BUILDING,
    ).values("saumi_key")[:1]

    def premise_total(status=None):
        rows = MunicipalPremise.objects.filter(building_id=OuterRef("pk"))
        if status:
            rows = rows.filter(status=status)
        return Coalesce(
            Subquery(
                rows.values("building_id").annotate(total=Count("pk")).values("total")[:1],
                output_field=IntegerField(),
            ),
            Value(0),
        )

    return MunicipalBuilding.objects.filter(subsystem=subsystem).annotate(
        saumi_key=Subquery(saumi_key),
        premise_count=premise_total(),
        free_count=premise_total(MunicipalPremise.Status.FREE),
    )


class UzhvFundListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/fund_list.html"
    page_title = "Жилфонд"
    context_object_name = "buildings"
    paginate_by = 20

    def get_paginate_by(self, queryset):
        raw = (self.request.GET.get("per_page") or "").strip()
        try:
            size = int(raw)
        except (TypeError, ValueError):
            return self.paginate_by
        if size in FUND_PAGE_SIZES:
            return size
        return self.paginate_by

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = apply_fund_list_filters(housing_fund_queryset(sub), self.request)
        return qs.annotate(occupied_count=F("premise_count") - F("free_count")).order_by(
            fund_list_order(self.request), "address"
        )

    def get(self, request, *args, **kwargs):
        remember_fund_list_query(request)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        from delayu.services.uzhv_fund_hub import exchange_summary

        ctx["saumi_exchange"] = exchange_summary(self.get_subsystem())
        ctx["condition_choices"] = MunicipalBuilding.Condition.choices
        ctx["filter_condition"] = self.request.GET.get("condition", "")
        ctx["filter_resettlement"] = self.request.GET.get("resettlement", "")
        ctx["filter_free"] = self.request.GET.get("free", "")
        ctx["filter_gap"] = self.request.GET.get("gap", "")
        ctx["filter_q"] = self.request.GET.get("q", "")
        ctx["filter_sort"] = self.request.GET.get("sort", "address")
        ctx["page_size_options"] = FUND_PAGE_SIZES
        ctx["page_size"] = self.get_paginate_by(self.object_list)
        ctx["export_query"] = self.request.GET.urlencode()
        page = ctx.get("page_obj")
        visible = list(page.object_list if page is not None else self.object_list)
        attach_fund_list_saumi(visible)
        located = list(
            MunicipalBuilding.objects.filter(subsystem=self.get_subsystem())
            .exclude(latitude__isnull=True)
            .exclude(longitude__isnull=True)
            .only(
                "id",
                "address",
                "latitude",
                "longitude",
                "condition",
                "in_resettlement_program",
            )
            .order_by("address")[:400]
        )
        ctx.update(map_block([*located, *visible], geocode_limit=0))
        return ctx


class UzhvFundExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request):
        from delayu.models_uzhv import UzhvSaumiLink

        sub = self.get_subsystem()
        qs = MunicipalBuilding.objects.filter(subsystem=sub).defer(
            "fias_facts", "rosreestr_facts", "notes"
        )
        q = (request.GET.get("q") or "").strip()
        if q:
            qs = filter_fund_query(qs, q)
        condition = request.GET.get("condition")
        if condition in dict(MunicipalBuilding.Condition.choices):
            qs = qs.filter(condition=condition)
        if request.GET.get("resettlement") == "1":
            qs = qs.filter(in_resettlement_program=True)
        if request.GET.get("free") == "1":
            qs = qs.filter(
                pk__in=MunicipalPremise.objects.filter(
                    building__subsystem=sub,
                    status=MunicipalPremise.Status.FREE,
                ).values("building_id")
            )
        gap = (request.GET.get("gap") or "").strip()
        if gap == "coords":
            qs = qs.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True))
        elif gap == "cadastral":
            qs = qs.filter(Q(cadastral_number="") | Q(cadastral_number__isnull=True))
        elif gap == "saumi":
            linked = UzhvSaumiLink.objects.filter(
                kind=UzhvSaumiLink.Kind.BUILDING,
                building_id__isnull=False,
            ).values("building_id")
            qs = qs.exclude(pk__in=linked)
        elif gap == "unfit":
            unfit_ids = UzhvSaumiLink.objects.filter(
                kind=UzhvSaumiLink.Kind.BUILDING,
                snapshot__contains={"Не проживать": "да"},
            ).values("building_id")
            qs = qs.filter(pk__in=unfit_ids)
        elif gap == "emergency":
            qs = qs.filter(condition=MunicipalBuilding.Condition.EMERGENCY)
        rows = list(qs)
        counts = {
            item["building_id"]: item
            for item in MunicipalPremise.objects.filter(building_id__in=[row.pk for row in rows])
            .values("building_id")
            .annotate(
                total=Count("id"),
                free=Count("id", filter=Q(status=MunicipalPremise.Status.FREE)),
            )
        }
        for building in rows:
            item = counts.get(building.pk) or {}
            building.premise_count = item.get("total") or 0
            building.free_count = item.get("free") or 0
            building.occupied_count = building.premise_count - building.free_count
        sort = fund_list_order(request)
        reverse = str(sort).startswith("-")
        key_name = str(sort).lstrip("-")
        if key_name == "address":
            rows.sort(key=lambda item: item.address or "", reverse=reverse)
        elif key_name == "floors":
            rows.sort(key=lambda item: (item.floors or 0, item.address or ""), reverse=reverse)
        elif key_name == "year_built":
            rows.sort(key=lambda item: (item.year_built or 0, item.address or ""), reverse=reverse)
        elif key_name == "total_area_sqm":
            rows.sort(key=lambda item: (item.total_area_sqm or 0, item.address or ""), reverse=reverse)
        elif key_name == "premise_count":
            rows.sort(key=lambda item: (item.premise_count or 0, item.address or ""), reverse=reverse)
        elif key_name == "free_count":
            rows.sort(key=lambda item: (item.free_count or 0, item.address or ""), reverse=reverse)
        else:
            rows.sort(key=lambda item: item.address or "")
        attach_fund_list_saumi(rows)
        data = []
        for building in rows:
            data.append(
                [
                    building.address,
                    building.floors or "",
                    building.year_built or "",
                    building.list_area or "",
                    building.get_condition_display(),
                    building.premise_count,
                    building.occupied_count,
                    building.free_count,
                    building.saumi_label,
                    "да" if building.has_coordinates else "",
                    building.cadastral_number or "",
                ]
            )
        return csv_response(
            "zhilfond.csv",
            [
                "Адрес",
                "Этажей",
                "Год",
                "Площадь",
                "Состояние",
                "Помещений",
                "Занято",
                "Свободно",
                "САУМИ",
                "Координаты",
                "Кадастр",
            ],
            data,
        )


def fund_premises_queryset(subsystem, request):
    from delayu.models_uzhv import UzhvSaumiLink

    qs = MunicipalPremise.objects.filter(building__subsystem=subsystem).select_related(
        "building", "personal_account"
    )
    q = (request.GET.get("q") or "").strip()
    if q:
        for word in fund_words(q):
            premise_ids = list(
                UzhvSaumiLink.objects.filter(
                    kind=UzhvSaumiLink.Kind.PREMISE,
                    saumi_key__icontains=word,
                ).values_list("premise_id", flat=True)[:800]
            )
            qs = qs.filter(
                Q(building__address__icontains=word)
                | Q(number__icontains=word)
                | Q(personal_account__account_number__icontains=word)
                | Q(building__cadastral_number__icontains=word)
                | Q(id__in=premise_ids or [0])
            )
    status = request.GET.get("status")
    if status in dict(MunicipalPremise.Status.choices):
        qs = qs.filter(status=status)
    if request.GET.get("unfit") == "1":
        qs = qs.filter(unfit_for_living=True)
    gap = (request.GET.get("gap") or "").strip()
    if gap == "rooms":
        qs = qs.filter(Q(rooms__isnull=True) | Q(rooms=0))
    elif gap == "account":
        qs = qs.filter(personal_account__isnull=True)
    elif gap == "saumi":
        linked = UzhvSaumiLink.objects.filter(kind=UzhvSaumiLink.Kind.PREMISE).values("premise_id")
        qs = qs.exclude(pk__in=linked)
    from django.db.models.expressions import RawSQL

    return qs.annotate(
        number_sort=RawSQL(
            "CAST(NULLIF(LEFT(regexp_replace(number, '[^0-9]', '', 'g'), 18), '') AS BIGINT)",
            [],
        )
    ).order_by("building__address", "number_sort", "number")


class UzhvFundPremisesListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/fund_premises_list.html"
    page_title = "Квартиры жилфонда"
    context_object_name = "premises"
    paginate_by = 20

    def get_paginate_by(self, queryset):
        raw = (self.request.GET.get("per_page") or "").strip()
        try:
            size = int(raw)
        except (TypeError, ValueError):
            return self.paginate_by
        if size in FUND_PAGE_SIZES:
            return size
        return self.paginate_by

    def get_queryset(self):
        return fund_premises_queryset(self.get_subsystem(), self.request)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["status_choices"] = MunicipalPremise.Status.choices
        ctx["filter_q"] = self.request.GET.get("q", "")
        ctx["filter_status"] = self.request.GET.get("status", "")
        ctx["filter_unfit"] = self.request.GET.get("unfit", "")
        ctx["filter_gap"] = self.request.GET.get("gap", "")
        ctx["page_size_options"] = FUND_PAGE_SIZES
        ctx["page_size"] = self.get_paginate_by(self.object_list)
        ctx["export_query"] = self.request.GET.urlencode()
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_card_is_limited

        role_code = getattr(get_membership_or_403(self.request).role, "code", "") or ""
        ctx["hide_personal"] = fund_card_is_limited(role_code)
        page = ctx.get("page_obj")
        visible = list(page.object_list if page is not None else self.object_list)
        from delayu.models_uzhv import UzhvSaumiLink

        keys = {
            row.premise_id: row.saumi_key
            for row in UzhvSaumiLink.objects.filter(
                premise_id__in=[item.pk for item in visible],
                kind=UzhvSaumiLink.Kind.PREMISE,
            )
        }
        for premise in visible:
            premise.saumi_key = keys.get(premise.pk, "")
        ctx["premises"] = visible
        return ctx


OKRUG_ORDER = ("западный", "центральный", "прикубанский", "карасунский")
OKRUG_TITLES = {
    "западный": "Западный",
    "центральный": "Центральный",
    "прикубанский": "Прикубанский",
    "карасунский": "Карасунский",
}


def okrug_register_queryset(subsystem, request):
    from delayu.models_uzhv import HousingOkrugRegisterChange
    from delayu.services.uzhv_okrug_register import ensure_okrug_register_storage

    ensure_okrug_register_storage()
    qs = HousingOkrugRegisterRow.objects.filter(subsystem=subsystem).select_related(
        "premise", "premise__building"
    )
    if (request.GET.get("excluded") or "").strip() == "1":
        qs = qs.filter(excluded=True)
    else:
        qs = qs.filter(excluded=False)
    district = (request.GET.get("district") or "").strip()
    if district in OKRUG_TITLES:
        qs = qs.filter(district=district)
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(street__icontains=q)
            | Q(house__icontains=q)
            | Q(flat__icontains=q)
            | Q(uk_name__icontains=q)
            | Q(residents__icontains=q)
            | Q(privat_names__icontains=q)
            | Q(privat_number__icontains=q)
            | Q(rights_info__icontains=q)
            | Q(exclude_info__icontains=q)
            | Q(premise__building__address__icontains=q)
        )
    if (request.GET.get("conflicts") or "").strip() == "1":
        conflict_ids = HousingOkrugRegisterChange.objects.filter(
            kind="import_keep", row__subsystem=subsystem
        ).values_list("row_id", flat=True)
        qs = qs.filter(pk__in=conflict_ids)
    if (request.GET.get("need_justice") or "").strip() == "1":
        qs = qs.filter(justice_request="")
    return qs.order_by("district", "street", "house", "flat")


def _okrug_can_change(request) -> bool:
    from delayu.services.access import get_membership_or_403
    from delayu.services.uzhv_roles import fund_card_is_limited

    role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
    return _can(request.user, "change") and not fund_card_is_limited(role_code)


def _okrug_hide_personal(request) -> bool:
    from delayu.services.access import get_membership_or_403
    from delayu.services.uzhv_roles import fund_card_is_limited

    role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
    return fund_card_is_limited(role_code)


def okrug_screen_headers():
    return [
        "Округ",
        "Улица",
        "Дом",
        "Литер",
        "Назначение",
        "Квартира",
        "Площадь",
        "Данные УК",
        "УК, ТСЖ",
        "ФИО",
        "Кол-во",
        "Приватизация: ФИО",
        "№ договора",
        "Дата",
        "Исключение из реестра",
        "Доп. сведения",
        "Права",
        "Доп. сведения о правах",
        "Служебные ордера",
        "Аварийность",
        "Дом аварийный",
        "Помещение непригодно",
        "САУМИ",
        "Сверка",
        "Юстиция, БТИ",
    ]


def okrug_screen_row(item, hide_personal: bool):
    hidden = "скрыт" if hide_personal else None
    check = []
    if item.number_mismatch:
        check.append("номер")
    if item.area_mismatch:
        check.append("площадь")
    if item.unfit_mismatch:
        check.append("непригодность")
    if item.saumi_area_mismatch:
        check.append("площадь САУМИ")
    if item.saumi_unfit_mismatch:
        check.append("непригодность САУМИ")
    return [
        item.district_title(),
        item.street,
        item.house,
        item.liter,
        item.purpose,
        item.flat,
        item.area,
        item.uk_data,
        item.uk_name,
        hidden or item.residents,
        item.resident_count,
        hidden or item.privat_names,
        item.privat_number,
        item.privat_date,
        item.exclude_info,
        item.exclude_extra,
        hidden or item.rights_info,
        item.rights_extra,
        item.service_order,
        item.emergency,
        "аварийный" if item.house_emergency else "исправный",
        "непригодно" if item.premise_unfit else "пригодно",
        item.saumi_state,
        "расхождение: " + ", ".join(check) if check else "совпало",
        item.justice_request,
    ]


class UzhvOkrugRegisterListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/okrug_register.html"
    page_title = "Реестр по округам"
    context_object_name = "rows"
    paginate_by = 50

    def get_paginate_by(self, queryset):
        raw = (self.request.GET.get("per_page") or "").strip()
        try:
            size = int(raw)
        except (TypeError, ValueError):
            return self.paginate_by
        if size in FUND_PAGE_SIZES:
            return size
        return self.paginate_by

    def get_queryset(self):
        return okrug_register_queryset(self.get_subsystem(), self.request)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_card_is_limited

        role_code = getattr(get_membership_or_403(self.request).role, "code", "") or ""
        from delayu.services.uzhv_okrug_register import annotate_okrug_rows

        ctx["hide_personal"] = fund_card_is_limited(role_code)
        ctx["can_change"] = _can(self.request.user, "change") and not fund_card_is_limited(role_code)
        ctx["filter_q"] = self.request.GET.get("q", "")
        ctx["filter_district"] = self.request.GET.get("district", "")
        ctx["filter_excluded"] = self.request.GET.get("excluded", "")
        ctx["filter_conflicts"] = self.request.GET.get("conflicts", "")
        ctx["filter_justice"] = self.request.GET.get("need_justice", "")
        ctx["okrug_choices"] = [(code, OKRUG_TITLES[code]) for code in OKRUG_ORDER]
        ctx["page_size_options"] = FUND_PAGE_SIZES
        ctx["page_size"] = self.get_paginate_by(self.object_list)
        ctx["export_query"] = self.request.GET.urlencode()
        annotate_okrug_rows(ctx["rows"])
        active = HousingOkrugRegisterRow.objects.filter(subsystem=self.get_subsystem(), excluded=False)
        counts = {
            row["district"]: row["total"]
            for row in active.values("district").annotate(total=Count("id"))
        }
        ctx["okrug_counts"] = [
            {"code": code, "title": OKRUG_TITLES[code], "total": counts.get(code, 0)}
            for code in OKRUG_ORDER
        ]
        ctx["register_total"] = sum(counts.values())
        ctx["excluded_total"] = HousingOkrugRegisterRow.objects.filter(
            subsystem=self.get_subsystem(), excluded=True
        ).count()
        return ctx


class UzhvOkrugRegisterExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request):
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_card_is_limited

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        hide_personal = fund_card_is_limited(role_code)
        rows = []
        for item in okrug_register_queryset(self.get_subsystem(), request)[:20000]:
            hidden = "скрыт" if hide_personal else None
            rows.append(
                [
                    OKRUG_TITLES.get(item.district, item.district),
                    item.street,
                    item.house,
                    item.liter,
                    item.purpose,
                    item.flat,
                    item.area,
                    item.uk_data,
                    item.uk_name,
                    hidden or item.residents,
                    item.resident_count,
                    hidden or item.privat_names,
                    item.privat_number,
                    item.privat_date,
                    item.exclude_info,
                    item.exclude_extra,
                    hidden or item.rights_info,
                    item.rights_extra,
                    item.service_order,
                    item.emergency,
                    item.justice_request,
                ]
            )
        return csv_response(
            "reestr-okrugov.csv",
            [
                "Округ",
                "Улица",
                "Дом",
                "Литер",
                "Назначение",
                "Квартира",
                "Площадь",
                "Данные УК",
                "УК, ТСЖ",
                "ФИО",
                "Кол-во лиц",
                "Приватизация: ФИО",
                "№ договора",
                "Дата договора",
                "Исключение из реестра",
                "Доп. сведения",
                "Права",
                "Доп. сведения о правах",
                "Служебные ордера",
                "Аварийность / непригодность",
                "Запрос юстиции, БТИ",
            ],
            rows,
        )


class UzhvOkrugRegisterExportXlsxView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request):
        from io import BytesIO

        from openpyxl import Workbook

        from delayu.services.uzhv_okrug_register import annotate_okrug_rows

        hide_personal = _okrug_hide_personal(request)
        items = list(okrug_register_queryset(self.get_subsystem(), request)[:20000])
        annotate_okrug_rows(items)
        book = Workbook()
        sheet = book.active
        sheet.title = "Реестр округов"
        sheet.append(okrug_screen_headers())
        for item in items:
            sheet.append(okrug_screen_row(item, hide_personal))
        buffer = BytesIO()
        book.save(buffer)
        response = HttpResponse(
            buffer.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="reestr-okrugov.xlsx"'
        return response


class UzhvOkrugRegisterUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/okrug_register_form.html"
    page_title = "Строка реестра округа"
    required_action = "change"

    def dispatch(self, request, *args, **kwargs):
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_edit_denied

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if fund_edit_denied(role_code):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def _row(self):
        from delayu.services.uzhv_okrug_register import ensure_okrug_register_storage

        ensure_okrug_register_storage()
        return get_object_or_404(
            HousingOkrugRegisterRow.objects.select_related("premise", "premise__building"),
            pk=self.kwargs["pk"],
            subsystem=self.get_subsystem(),
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        row = self._row()
        ctx["row"] = row
        ctx["premise"] = row.premise
        ctx["building"] = row.premise.building
        ctx["form"] = HousingOkrugRegisterForm(instance=row)
        ctx["page_title"] = f"Реестр округа, кв. {row.flat or row.premise.number}"
        return ctx

    def post(self, request, pk):
        from delayu.services.uzhv_okrug_register import save_okrug_register_edit

        row = self._row()
        form = HousingOkrugRegisterForm(request.POST, instance=row)
        if form.is_valid():
            try:
                save_okrug_register_edit(row, form.cleaned_data, actor=request.user)
            except ValueError as exc:
                form.add_error("flat", str(exc))
            else:
                messages.success(request, "Строка реестра сохранена")
                return redirect(f"{reverse('uzhv-fund-okrug')}?district={row.district}")
        return self.render_to_response(
            {
                **self.get_context_data(),
                "form": form,
                "row": row,
                "premise": row.premise,
                "building": row.premise.building,
            }
        )


class UzhvOkrugRegisterCellView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def dispatch(self, request, *args, **kwargs):
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_edit_denied

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if fund_edit_denied(role_code):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, pk):
        from delayu.services.uzhv_okrug_register import (
            ensure_okrug_register_storage,
            patch_okrug_register_cell,
        )

        ensure_okrug_register_storage()
        row = get_object_or_404(HousingOkrugRegisterRow, pk=pk, subsystem=self.get_subsystem())
        field = (request.POST.get("field") or "").strip()
        value = request.POST.get("value") or ""
        if _okrug_hide_personal(request) and field in {"residents", "privat_names", "rights_info"}:
            return JsonResponse({"ok": False, "error": "Это поле скрыто"}, status=403)
        try:
            saved = patch_okrug_register_cell(row, field, value, actor=request.user)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        return JsonResponse({"ok": True, "value": saved})


class UzhvOkrugRegisterHistoryView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        from delayu.models_uzhv import HousingOkrugRegisterChange
        from delayu.services.uzhv_okrug_register import FIELD_TITLES, ensure_okrug_register_storage

        ensure_okrug_register_storage()
        row = get_object_or_404(HousingOkrugRegisterRow, pk=pk, subsystem=self.get_subsystem())
        hide_personal = _okrug_hide_personal(request)
        items = []
        for change in HousingOkrugRegisterChange.objects.filter(row=row)[:80]:
            old_value = change.old_value
            new_value = change.new_value
            if hide_personal and change.field in {"residents", "privat_names", "rights_info"}:
                old_value = "скрыт"
                new_value = "скрыт"
            items.append(
                {
                    "when": change.created_at.strftime("%d.%m.%Y %H:%M"),
                    "actor": change.actor_name,
                    "field": FIELD_TITLES.get(change.field, change.field),
                    "old": old_value,
                    "new": new_value,
                    "kind": change.kind,
                }
            )
        return JsonResponse({"items": items})


class UzhvOkrugRegisterActionView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "change"

    def dispatch(self, request, *args, **kwargs):
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_edit_denied

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if fund_edit_denied(role_code):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def post(self, request):
        from delayu.services.uzhv_okrug_register import (
            add_okrug_register_row,
            ensure_okrug_register_storage,
            exclude_okrug_register_row,
            restore_okrug_register_row,
        )

        ensure_okrug_register_storage()
        action = (request.POST.get("action") or "").strip()
        nxt = request.POST.get("next") or reverse("uzhv-fund-okrug")
        try:
            if action == "add":
                premise = get_object_or_404(
                    MunicipalPremise.objects.select_related("building"),
                    pk=request.POST.get("premise_id"),
                    building__subsystem=self.get_subsystem(),
                )
                add_okrug_register_row(
                    self.get_subsystem(),
                    premise,
                    (request.POST.get("district") or "").strip(),
                    actor=request.user,
                )
                messages.success(request, "Строка добавлена в реестр")
            elif action == "exclude":
                row = get_object_or_404(
                    HousingOkrugRegisterRow,
                    pk=request.POST.get("row_id"),
                    subsystem=self.get_subsystem(),
                )
                exclude_okrug_register_row(row, request.POST.get("reason") or "", actor=request.user)
                messages.success(request, "Строка исключена из реестра")
            elif action == "restore":
                row = get_object_or_404(
                    HousingOkrugRegisterRow,
                    pk=request.POST.get("row_id"),
                    subsystem=self.get_subsystem(),
                )
                restore_okrug_register_row(row, actor=request.user)
                messages.success(request, "Строка возвращена в реестр")
            else:
                messages.error(request, "Неизвестное действие")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect(nxt)


class UzhvOkrugRegisterCompareView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/okrug_register_compare.html"
    page_title = "Сверка дат реестра"

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_okrug_register import (
            FIELD_TITLES,
            compare_okrug_dates,
            ensure_okrug_snapshots,
        )

        ctx = super().get_context_data(**kwargs)
        subsystem = self.get_subsystem()
        dates = ensure_okrug_snapshots(subsystem)
        left = (self.request.GET.get("left") or "").strip()
        right = (self.request.GET.get("right") or "").strip()
        if not left and dates:
            left = dates[0]
        if not right and dates:
            right = dates[-1]
        ctx["source_dates"] = dates
        ctx["left"] = left
        ctx["right"] = right
        ctx["hide_personal"] = _okrug_hide_personal(self.request)
        ctx["field_titles"] = FIELD_TITLES
        if left and right and left != right:
            result = compare_okrug_dates(subsystem, left, right)
            ctx["added"] = result["added"][:200]
            ctx["excluded"] = result["excluded"][:200]
            changed = result["changed"][:200]
            for row in changed:
                for diff in row["diffs"]:
                    diff["title"] = FIELD_TITLES.get(diff["field"], diff["field"])
            ctx["changed"] = changed
            ctx["added_total"] = len(result["added"])
            ctx["excluded_total"] = len(result["excluded"])
            ctx["changed_total"] = len(result["changed"])
        else:
            ctx["added"] = []
            ctx["excluded"] = []
            ctx["changed"] = []
            ctx["added_total"] = 0
            ctx["excluded_total"] = 0
            ctx["changed_total"] = 0
        return ctx


class UzhvFundPremisesExportView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request):
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_card_is_limited

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        hide_personal = fund_card_is_limited(role_code)
        rows = []
        for premise in fund_premises_queryset(self.get_subsystem(), request)[:5000]:
            account = ""
            if hide_personal:
                account = "скрыт"
            elif getattr(premise, "personal_account", None):
                account = premise.personal_account.account_number
            rows.append(
                [
                    premise.building.address,
                    premise.number,
                    premise.area_sqm or "",
                    premise.rooms or "",
                    premise.get_status_display(),
                    account,
                    "да" if premise.unfit_for_living else "",
                ]
            )
        return csv_response(
            "kvartiry.csv",
            ["Адрес", "Номер", "Площадь", "Комнат", "Статус", "Лицевой счёт", "Непригодно"],
            rows,
        )


class UzhvFundMapView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/fund_map.html"
    page_title = "Карта жилфонда"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        from delayu.services.uzhv_map import (
            buildings_for_map,
            map_center_for_points,
            map_points_for_uzhv,
        )

        building_pts = buildings_for_map(sub)
        include_geo = user_can(self.request.user, "M67", "view")
        all_pts = map_points_for_uzhv(sub, include_geo_objects=include_geo)
        center = map_center_for_points(all_pts)
        ctx["map_points_json"] = json.dumps(all_pts)
        ctx["map_center_json"] = json.dumps([center[0], center[1]])
        ctx["building_count"] = len(building_pts)
        ctx["geo_count"] = max(0, len(all_pts) - len(building_pts))
        map_qs = (
            MunicipalBuilding.objects.filter(subsystem=sub)
            .exclude(latitude__isnull=True)
            .exclude(longitude__isnull=True)
            .order_by("address")
        )
        map_q = (self.request.GET.get("q") or "").strip()
        if map_q:
            for word in fund_words(map_q):
                map_qs = map_qs.filter(
                    Q(address__icontains=word) | Q(cadastral_number__icontains=word)
                )
        ctx["buildings_with_coords"] = map_qs
        ctx["filter_q"] = map_q
        if map_q:
            ctx["building_count"] = map_qs.count()
        ctx["can_create"] = _can(self.request.user, "create")
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["can_gis"] = user_can(self.request.user, "M67", "view")
        ctx["unplaced_count"] = MunicipalBuilding.objects.filter(
            subsystem=sub, latitude__isnull=True
        ).count()
        return ctx

    def post(self, request):
        from urllib.parse import urlencode

        from django.urls import reverse

        if not _can(request.user, "change"):
            return redirect(reverse("uzhv-fund-map") + "?placed=denied")
        from delayu.services.uzhv_map import remember_coordinates

        sub = self.get_subsystem()
        missing = MunicipalBuilding.objects.filter(subsystem=sub, latitude__isnull=True).order_by("pk")
        total = missing.count()
        skip = int(request.session.get("uzhv_geocode_skip") or 0)
        if skip >= total:
            skip = 0
        houses = list(missing[skip:skip + 12])
        saved = remember_coordinates(houses, limit=12) if houses else 0
        request.session["uzhv_geocode_skip"] = skip + len(houses)
        left = MunicipalBuilding.objects.filter(subsystem=sub, latitude__isnull=True).count()
        query = urlencode({"placed": saved, "tried": len(houses), "left": left})
        return redirect(reverse("uzhv-fund-map") + "?" + query)

class UzhvBuildingCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/building_form.html"
    page_title = "Новый МКД"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        ctx["form"] = MunicipalBuildingForm()
        ctx["building"] = None
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = MunicipalBuildingForm(request.POST)
        form.instance.subsystem = sub
        if form.is_valid():
            building = form.save(commit=False)
            building.subsystem = sub
            building.save()
            messages.success(request, "МКД добавлен")
            return redirect("uzhv-building-detail", pk=building.pk)
        return self.render_to_response({**self.get_context_data(), "form": form})

class UzhvBuildingUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/building_form.html"
    page_title = "Редактирование МКД"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        building = get_object_or_404(MunicipalBuilding, pk=self.kwargs["pk"], subsystem=sub)
        ctx["building"] = building
        ctx["form"] = MunicipalBuildingForm(instance=building)
        ctx["page_title"] = building.address
        from delayu.services.uzhv_map import building_map_point, map_center_for_points

        map_pt = building_map_point(building)
        map_points = [map_pt] if map_pt else []
        center = map_center_for_points(map_points)
        ctx["map_points"] = map_points
        ctx["map_points_json"] = json.dumps(map_points)
        ctx["map_center_json"] = json.dumps([center[0], center[1]])
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        building = get_object_or_404(MunicipalBuilding, pk=pk, subsystem=sub)
        form = MunicipalBuildingForm(request.POST, instance=building)
        if form.is_valid():
            form.save()
            messages.success(request, "МКД сохранён")
            return redirect("uzhv-building-detail", pk=building.pk)
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "building": building}
        )

class UzhvBuildingDetailView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/building_detail.html"
    page_title = "МКД"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        building = get_object_or_404(MunicipalBuilding, pk=self.kwargs["pk"], subsystem=sub)
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import can_open_fund_card, fund_card_is_limited

        role_code = getattr(get_membership_or_403(self.request).role, "code", "") or ""
        if not can_open_fund_card(role_code, building):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        limited = fund_card_is_limited(role_code)
        ctx["hide_personal"] = limited
        ctx["building"] = building
        ctx["page_title"] = building.address
        premises = sorted_premises(
            building.premises.select_related("personal_account").all()
        )
        from delayu.services.uzhv_fund_hub import building_feed

        feed = building_feed(building)
        for premise in premises:
            premise.saumi_key = feed["premise_links"].get(premise.pk, "")
        ctx["premises"] = premises
        ctx["fund_feed"] = feed
        ctx["premise_total"] = len(premises)
        ctx["premise_free"] = sum(1 for item in premises if item.status == MunicipalPremise.Status.FREE)
        ctx["premise_occupied"] = sum(1 for item in premises if item.status == MunicipalPremise.Status.OCCUPIED)
        from delayu.models_uzhv import HousingContract
        from delayu.services.uzhv_contract_desk import not_resettled
        from delayu.services.uzhv_timeline import build_fund_timeline, saumi_history_rows

        ctx["building_contracts"] = (
            HousingContract.objects.filter(premise__building=building)
            .select_related("citizen", "premise")
            .order_by("-signed_at")[:30]
        )
        ctx["not_resettled"] = not_resettled(building)
        ctx["timeline"] = build_fund_timeline(building, request=self.request)
        ctx["saumi_history"] = saumi_history_rows(building, limit=200)
        from delayu.services.uzhv_saumi import (
            building_saumi_link,
            building_saumi_views,
            saumi_brief_rows,
            saumi_presentation,
        )

        saumi = building_saumi_link(building)
        ctx["saumi"] = saumi
        ctx["saumi_view"] = saumi_presentation(saumi)
        ctx["saumi_views"] = building_saumi_views(building)
        ctx["saumi_brief"] = saumi_brief_rows((saumi.snapshot or {}) if saumi else {})
        ctx["saumi_key"] = saumi.saumi_key if saumi else ""
        ctx["saumi_closed"] = bool(saumi and saumi.closed_in_saumi)
        ctx["saumi_unfit"] = bool(saumi and (saumi.snapshot or {}).get("Не проживать") == "да")
        ctx["saumi_link_count"] = len(ctx["saumi_views"])
        from delayu.services.uzhv_registry import registry_notice

        from delayu.services.uzhv_registry import fias_rows, rosreestr_rows

        ctx["registry_notice"] = registry_notice(self.request.GET)
        ctx["fias_rows"] = fias_rows(building.fias_facts)
        ctx["rosreestr_rows"] = rosreestr_rows(building.rosreestr_facts)
        ctx["geo_miss"] = self.request.GET.get("geo") == "miss"
        ctx["geo_saved"] = self.request.GET.get("geo") == "saved"
        ctx["geo_cleared"] = self.request.GET.get("geo") == "cleared"
        ctx["saumi_dump_date"] = "08.12.2026"
        ctx["page_card_class"] = "uzhv-building-page"
        ctx["premise_form"] = MunicipalPremiseForm()
        ctx["fund_list_url"] = fund_list_back_url(self.request)
        ctx["premise_filter"] = (self.request.GET.get("premises") or "").strip()
        ctx["can_create"] = _can(self.request.user, "create") and not limited
        ctx["can_change"] = _can(self.request.user, "change") and not limited
        from delayu.services.uzhv_map import building_map_point, map_center_for_points

        map_pt = building_map_point(building)
        map_points = [map_pt] if map_pt else []
        center = map_center_for_points(map_points)
        ctx["map_points"] = map_points
        ctx["map_points_json"] = json.dumps(map_points)
        ctx["map_center_json"] = json.dumps([center[0], center[1]])
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        building = get_object_or_404(MunicipalBuilding, pk=pk, subsystem=sub)
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_edit_denied

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if fund_edit_denied(role_code):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        action = (request.POST.get("action") or "").strip()
        if action in ("fias", "rosreestr_area", "geocode", "geocode_clear"):
            if not _can(request.user, "change"):
                from django.core.exceptions import PermissionDenied

                raise PermissionDenied
            from django.urls import reverse

            from delayu.services.uzhv_registry import apply_fias, apply_rosreestr_area

            target = reverse("uzhv-building-detail", args=[building.pk])
            if action == "fias":
                return redirect(f"{target}?fias={apply_fias(building)}")
            if action == "geocode_clear":
                building.latitude = None
                building.longitude = None
                building.save(update_fields=["latitude", "longitude"])
                return redirect(f"{target}?geo=cleared")
            if action == "geocode":
                from delayu.services.uzhv_map import locate_address

                point = locate_address(building.address)
                if point is None:
                    return redirect(f"{target}?geo=miss")
                building.latitude, building.longitude = point
                building.save(update_fields=["latitude", "longitude"])
                return redirect(f"{target}?geo=saved")
            code, sqm = apply_rosreestr_area(building)
            extra = f"&sqm={sqm}" if sqm else ""
            return redirect(f"{target}?area={code}{extra}")
        if not _can(request.user, "create"):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        form = MunicipalPremiseForm(request.POST)
        if form.is_valid():
            premise = form.save(commit=False)
            premise.building = building
            premise.save()
            messages.success(request, f"Помещение {premise.number} добавлено")
        else:
            messages.error(request, "Проверьте данные помещения")
        return redirect("uzhv-building-detail", pk=building.pk)

class UzhvPremiseDetailView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/premise_detail.html"
    page_title = "Помещение"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        premise = get_object_or_404(
            MunicipalPremise.objects.select_related("building", "personal_account"),
            pk=self.kwargs["pk"],
            building__subsystem=sub,
        )
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import can_open_fund_card, fund_card_is_limited
        from delayu.services.uzhv_contract_desk import premise_contracts
        from delayu.services.uzhv_timeline import build_fund_timeline, saumi_history_rows
        from delayu.models_uzhv import UzhvSaumiLink, UzhvSaumiPackage

        role_code = getattr(get_membership_or_403(self.request).role, "code", "") or ""
        if not can_open_fund_card(role_code, premise.building, premise):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        limited = fund_card_is_limited(role_code)
        link = UzhvSaumiLink.objects.filter(premise=premise, kind=UzhvSaumiLink.Kind.PREMISE).first()
        ctx["premise"] = premise
        ctx["building"] = premise.building
        ctx["page_title"] = str(premise)
        ctx["hide_personal"] = limited
        ctx["can_change"] = _can(self.request.user, "change") and not limited
        ctx["premise_contracts"] = premise_contracts(premise)
        ctx["timeline"] = build_fund_timeline(premise.building, premise, request=self.request)
        ctx["saumi_history"] = saumi_history_rows(premise.building, premise, limit=200)
        ctx["saumi_key"] = link.saumi_key if link else ""
        ctx["saumi_snapshot"] = (link.snapshot or {}) if link else {}
        from delayu.services.uzhv_saumi import saumi_brief_rows, saumi_presentation

        ctx["saumi"] = link
        ctx["saumi_view"] = saumi_presentation(link)
        ctx["saumi_brief"] = saumi_brief_rows(ctx["saumi_snapshot"], apartment=True)
        ctx["saumi_living"] = ctx["saumi_snapshot"].get("Жилая площадь, м²") or ""
        ctx["saumi_floor"] = ctx["saumi_snapshot"].get("Этаж") or ""
        ctx["saumi_cadastral"] = ctx["saumi_snapshot"].get("Кадастровый номер") or ""
        ctx["saumi_closed"] = bool(link and link.closed_in_saumi)
        ctx["saumi_unfit"] = (link.snapshot or {}).get("Не проживать") == "да" if link else False
        ctx["packages"] = list(UzhvSaumiPackage.objects.filter(premise=premise).order_by("-created_at")[:12])
        from delayu.services.uzhv_okrug_register import ensure_okrug_register_storage

        ensure_okrug_register_storage()
        ctx["okrug_row"] = HousingOkrugRegisterRow.objects.filter(premise=premise).first()
        neighbors = premise_neighbors(premise)
        ctx["prev_premise"] = neighbors[0]
        ctx["next_premise"] = neighbors[1]
        ctx["from_fund"] = self.request.GET.get("from") == "fund"
        ctx["fund_list_url"] = fund_list_back_url(self.request)
        if ctx["from_fund"]:
            ctx["premise_back_url"] = f"{reverse('uzhv-fund')}?open={premise.building_id}"
            saved = self.request.session.get(FUND_LIST_SESSION) or ""
            if saved:
                ctx["premise_back_url"] = f"{reverse('uzhv-fund')}?{saved}&open={premise.building_id}"
            ctx["premise_back_label"] = "← К реестру"
        else:
            ctx["premise_back_url"] = reverse("uzhv-building-detail", args=[premise.building_id])
            ctx["premise_back_label"] = "← Назад к дому"
        return ctx


class UzhvPremiseUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/premise_form.html"
    page_title = "Помещение"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        premise = get_object_or_404(
            MunicipalPremise.objects.select_related("building"),
            pk=self.kwargs["pk"],
            building__subsystem=sub,
        )
        ctx["premise"] = premise
        ctx["building"] = premise.building
        ctx["form"] = MunicipalPremiseForm(instance=premise)
        ctx["page_title"] = str(premise)
        from delayu.services.uzhv_contract_desk import premise_contracts

        ctx["premise_contracts"] = premise_contracts(premise)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        premise = get_object_or_404(
            MunicipalPremise.objects.select_related("building"),
            pk=pk,
            building__subsystem=sub,
        )
        form = MunicipalPremiseForm(request.POST, instance=premise)
        if form.is_valid():
            premise = form.save()
            from delayu.services.uzhv_fund_hub import receive_unfit

            receive_unfit(premise)
            messages.success(request, "Помещение сохранено")
            return redirect("uzhv-premise-detail", pk=premise.pk)
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "premise": premise, "building": premise.building}
        )

class UzhvResettlementListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/resettlement_list.html"
    page_title = "Расселение аварийного фонда"
    context_object_name = "buildings"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = MunicipalBuilding.objects.filter(subsystem=sub).filter(
            Q(in_resettlement_program=True)
            | Q(condition=MunicipalBuilding.Condition.EMERGENCY)
            | Q(condition=MunicipalBuilding.Condition.RENOVATION)
        )
        act = (self.request.GET.get("act") or "").strip()
        if act:
            qs = qs.filter(reconstruction_program__icontains=f"№ {act}")
        return qs.order_by("address")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["filter_act"] = (self.request.GET.get("act") or "").strip()
        page = ctx.get("page_obj")
        visible = list(page.object_list if page is not None else self.object_list)
        located = list(
            self.get_queryset()
            .exclude(latitude__isnull=True)
            .exclude(longitude__isnull=True)[:400]
        )
        ctx.update(map_block([*located, *visible], geocode_limit=0))
        return ctx


class UzhvResettlementDecreesView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/resettlement_decrees.html"
    page_title = "Постановления по аварийности"

    def get_context_data(self, **kwargs):
        from delayu.services.uzhv_mpa import emergency_decree_groups

        ctx = super().get_context_data(**kwargs)
        query = (self.request.GET.get("q") or "").strip().lower()
        rows = emergency_decree_groups(self.get_subsystem())
        if query:
            rows = [
                row
                for row in rows
                if query in row.number.lower()
                or query in row.label.lower()
                or query in (row.title or "").lower()
            ]
        page = Paginator(rows, 25).get_page(self.request.GET.get("page") or 1)
        ctx["page_obj"] = page
        ctx["decrees"] = page.object_list
        ctx["filter_q"] = self.request.GET.get("q") or ""
        return ctx

class UzhvUnfitPremiseModalView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    def get(self, request, pk):
        sub = self.get_subsystem()
        premise = get_object_or_404(
            MunicipalPremise.objects.select_related("building"),
            pk=pk,
            building__subsystem=sub,
            unfit_for_living=True,
        )
        from delayu.services.uzhv_map import remember_coordinates

        remember_coordinates([premise.building], limit=1)
        premise.building.refresh_from_db(fields=["latitude", "longitude"])
        return render(
            request,
            "platform/uzhv/_unfit_premise_modal.html",
            {
                "premise": premise,
                "building": premise.building,
                "reason_lines": _unfit_reason_lines(premise.unfit_reason),
                "can_change": _can(request.user, "change"),
                **map_block([premise.building], geocode_limit=0),
            },
        )


def _unfit_reason_lines(reason: str) -> list[tuple[str, str]]:
    lines = []
    for raw in (reason or "").splitlines():
        text = raw.strip()
        if not text or text.startswith("Источник:"):
            continue
        if ":" in text:
            label, value = text.split(":", 1)
            lines.append((label.strip(), value.strip()))
        else:
            lines.append(("Примечание", text))
    return lines


class UzhvUnfitPremisesListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/unfit_premises_list.html"
    page_title = "Непригодные помещения"
    context_object_name = "premises"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        return (
            MunicipalPremise.objects.filter(building__subsystem=sub, unfit_for_living=True)
            .select_related("building")
            .order_by("building__address", "number")
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        page = ctx.get("page_obj")
        visible = list(page.object_list if page is not None else self.object_list)
        houses = []
        seen = set()
        for premise in visible:
            if premise.building_id in seen:
                continue
            seen.add(premise.building_id)
            houses.append(premise.building)
        located = list(
            MunicipalBuilding.objects.filter(
                subsystem=self.get_subsystem(),
                premises__unfit_for_living=True,
            )
            .exclude(latitude__isnull=True)
            .exclude(longitude__isnull=True)
            .distinct()[:400]
        )
        ctx.update(map_block([*located, *houses], geocode_limit=0))
        return ctx

class UzhvReconstructionListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/reconstruction_list.html"
    page_title = "Зоны реконструкции"
    context_object_name = "buildings"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = MunicipalBuilding.objects.filter(
            subsystem=sub, in_reconstruction_zone=True
        ).order_by("address")
        q = (self.request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(address__icontains=q) | Q(reconstruction_program__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        return ctx

class UzhvPersonalAccountsListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/personal_accounts_list.html"
    page_title = "Лицевые счета"
    context_object_name = "accounts"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = (
            HousingPersonalAccount.objects.filter(subsystem=sub)
            .select_related("premise", "premise__building", "tenant_citizen")
            .order_by("account_number")
        )
        family_name = Subquery(
            HousingPersonalAccountMember.objects.filter(account_id=OuterRef("pk"))
            .exclude(full_name="")
            .order_by("sort_order", "pk")
            .values("full_name")[:1]
        )
        qs = qs.annotate(family_name=family_name)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            from delayu.uzhv.lookup import premise_q

            qs = qs.filter(
                Q(account_number__icontains=q)
                | premise_q(q, "premise__building__address", "premise__number")
                | Q(tenant_citizen__last_name__icontains=q)
                | Q(tenant_citizen__first_name__icontains=q)
                | Q(members__full_name__icontains=q)
            ).distinct()
        if self.request.GET.get("active") == "1":
            qs = qs.filter(is_active=True)
        elif self.request.GET.get("active") == "0":
            qs = qs.filter(is_active=False)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["filter_active"] = self.request.GET.get("active", "")
        return ctx

class UzhvPersonalAccountEditView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/personal_account_form.html"
    required_action = "change"

    def _premise(self):
        sub = self.get_subsystem()
        return get_object_or_404(
            MunicipalPremise.objects.select_related("building", "personal_account"),
            pk=self.kwargs["premise_pk"],
            building__subsystem=sub,
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        premise = self._premise()
        account = ensure_personal_account(premise, user=self.request.user)
        sub = self.get_subsystem()
        ctx["premise"] = premise
        ctx["building"] = premise.building
        ctx["account"] = account
        ctx["page_title"] = f"ЛС {account.account_number}"
        ctx["form"] = kwargs.get(
            "form",
            HousingPersonalAccountForm(instance=account, subsystem=sub),
        )
        ctx["members"] = account.members.order_by("sort_order", "full_name")
        ctx["history"] = account.history.select_related("changed_by").order_by("-changed_at")[:20]
        ctx["member_form"] = kwargs.get("member_form", HousingPersonalAccountMemberForm())
        return ctx

    def post(self, request, premise_pk):
        premise = self._premise()
        account = ensure_personal_account(premise, user=request.user)
        sub = self.get_subsystem()
        action = request.POST.get("action", "save")

        if action == "delete_member":
            mid = request.POST.get("member_id")
            if mid and mid.isdigit():
                HousingPersonalAccountMember.objects.filter(pk=int(mid), account=account).delete()
                record_account_history(account, "Удалён член семьи из состава ЛС", request.user)
                messages.success(request, "Запись удалена")
            return redirect("uzhv-personal-account-edit", premise_pk=premise_pk)

        if action == "add_member":
            form = HousingPersonalAccountMemberForm(request.POST)
            if form.is_valid():
                member = form.save(commit=False)
                member.account = account
                member.save()
                record_account_history(
                    account, f"Добавлен в состав: {member.full_name}", request.user
                )
                messages.success(request, "Член семьи добавлен")
                return redirect("uzhv-personal-account-edit", premise_pk=premise_pk)
            return self.render_to_response(self.get_context_data(member_form=form))

        form = HousingPersonalAccountForm(request.POST, instance=account, subsystem=sub)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.save()
            from delayu.services.uzhv_fund_hub import receive_account

            receive_account(obj)
            record_account_history(account, "Обновлены сведения лицевого счёта", request.user)
            messages.success(request, "Лицевой счёт сохранён")
            return redirect("uzhv-personal-account-edit", premise_pk=premise_pk)
        return self.render_to_response(self.get_context_data(form=form))

class UzhvPersonalAccountExtractView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    required_action = "view"

    def get(self, request, pk):
        sub = self.get_subsystem()
        account = get_object_or_404(
            HousingPersonalAccount.objects.select_related(
                "premise", "premise__building", "tenant_citizen"
            ).prefetch_related("members", "history"),
            pk=pk,
            subsystem=sub,
        )
        from delayu.services.uzhv_documents import (
            get_uzhv_print_template,
            http_print_response,
        )
        from delayu.services.uzhv_personal_account import build_account_extract_context

        fmt = (request.GET.get("format") or request.GET.get("fmt") or "").lower()
        try:
            title, text = render_personal_account_document(account)
        except KeyError:
            from django.http import Http404

            raise Http404("Шаблон не найден") from None
        tpl = get_uzhv_print_template(account.subsystem, "uzhv_personal_account_extract")
        return http_print_response(
            tpl,
            title,
            text,
            build_account_extract_context(account),
            f"extract-{account.account_number}",
            fmt,
        )

class UzhvPrivatePremisesListView(UzhvSubsystemMixin, ModulePermissionMixin, ListView):
    template_name = "platform/uzhv/private_premises_list.html"
    page_title = "Частный фонд"
    context_object_name = "premises"
    paginate_by = 25

    def get_queryset(self):
        sub = self.get_subsystem()
        qs = PrivateManagedPremise.objects.filter(subsystem=sub).order_by("address", "premise_number")
        q = (self.request.GET.get("q") or "").strip()
        if q:
            from delayu.uzhv.lookup import premise_q

            qs = qs.filter(
                premise_q(q, "address", "premise_number")
                | Q(owner_name__icontains=q)
                | Q(cadastral_number__icontains=q)
            )
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["can_change"] = _can(self.request.user, "change")
        ctx["can_create"] = _can(self.request.user, "create")
        return ctx

class UzhvPrivatePremiseCreateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/private_premise_form.html"
    page_title = "Новое помещение частного фонда"
    required_action = "create"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["form"] = kwargs.get("form", PrivateManagedPremiseForm())
        return ctx

    def post(self, request):
        sub = self.get_subsystem()
        form = PrivateManagedPremiseForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.subsystem = sub
            obj.save()
            messages.success(request, "Помещение добавлено")
            return redirect("uzhv-private-premises")
        return self.render_to_response(self.get_context_data(form=form))

class UzhvPrivatePremiseUpdateView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    template_name = "platform/uzhv/private_premise_form.html"
    required_action = "change"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        premise = get_object_or_404(PrivateManagedPremise, pk=self.kwargs["pk"], subsystem=sub)
        ctx["premise"] = premise
        ctx["page_title"] = str(premise)
        ctx["form"] = PrivateManagedPremiseForm(instance=premise)
        return ctx

    def post(self, request, pk):
        sub = self.get_subsystem()
        premise = get_object_or_404(PrivateManagedPremise, pk=pk, subsystem=sub)
        form = PrivateManagedPremiseForm(request.POST, instance=premise)
        if form.is_valid():
            form.save()
            messages.success(request, "Сохранено")
            return redirect("uzhv-private-premises")
        return self.render_to_response(
            {**self.get_context_data(), "form": form, "premise": premise}
        )

__all__ = [
    'UzhvBuildingModalView',
    'UzhvFundListView',
    'UzhvFundExportView',
    'UzhvFundPremisesListView',
    'UzhvFundPremisesExportView',
    'UzhvOkrugRegisterListView',
    'UzhvOkrugRegisterExportView',
    'UzhvFundMapView',
    'UzhvBuildingCreateView',
    'UzhvBuildingUpdateView',
    'UzhvBuildingDetailView',
    'UzhvPremiseDetailView',
    'UzhvPremiseUpdateView',
    'UzhvResettlementListView',
    'UzhvResettlementDecreesView',
    'UzhvUnfitPremiseModalView',
    'UzhvUnfitPremisesListView',
    'UzhvReconstructionListView',
    'UzhvPersonalAccountsListView',
    'UzhvPersonalAccountEditView',
    'UzhvPersonalAccountExtractView',
    'UzhvPrivatePremisesListView',
    'UzhvPrivatePremiseCreateView',
    'UzhvPrivatePremiseUpdateView',
    'UzhvFundExchangeView',
]


class UzhvFundExchangeView(UzhvSubsystemMixin, ModulePermissionMixin, TemplateView):
    """Жилфонд забирает сведения САУМИ и собирает пакеты на возврат."""

    template_name = "platform/uzhv/fund_exchange.html"
    page_title = "Обмен жилфонда с САУМИ"
    required_action = "view"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from delayu.services.uzhv_fund_hub import exchange_summary

        from delayu.services.uzhv_fund_hub import match_queue_rows

        summary = exchange_summary(self.get_subsystem())
        page = self.request.GET.get("page") or 1
        query = (self.request.GET.get("q") or "").strip()
        matched = match_queue_rows(self.get_subsystem(), page=page, query=query)
        summary["match_rows"] = matched["rows"]
        summary["match_page"] = matched["page"]
        summary["match_pages"] = matched["pages"]
        summary["match_prev"] = matched["page"] - 1
        summary["match_next"] = matched["page"] + 1
        summary["match_query"] = matched["query"]
        summary["match_queue"] = matched["total"] if query else summary["match_queue"]
        ctx["exchange"] = summary
        ctx["last_pull"] = self.request.session.get("uzhv_last_pull") or {}
        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_card_is_limited, fund_edit_denied

        role_code = getattr(get_membership_or_403(self.request).role, "code", "") or ""
        ctx["can_change"] = _can(self.request.user, "change") and not fund_edit_denied(role_code)
        return ctx

    def post(self, request):
        from django.core.exceptions import PermissionDenied

        from delayu.services.uzhv_fund_hub import pull_into_fund, send_from_fund

        from delayu.services.access import get_membership_or_403
        from delayu.services.uzhv_roles import fund_edit_denied

        role_code = getattr(get_membership_or_403(request).role, "code", "") or ""
        if not _can(request.user, "change") or fund_edit_denied(role_code):
            raise PermissionDenied
        action = (request.POST.get("action") or "").strip()
        sub = self.get_subsystem()
        if action == "pull":
            result = pull_into_fund(sub)
            if result.get("error"):
                messages.error(request, result["error"])
            else:
                from delayu.services.uzhv_fund_hub import pull_count_view

                counts = pull_count_view(result)
                request.session["uzhv_last_pull"] = counts
                source = "живой САУМИ" if result.get("source") == "oracle" else "локальная выгрузка САУМИ"
                messages.success(
                    request,
                    "Жилфонд забрал сведения из {source}: связано {linked}, создано {created}, "
                    "обновлено {refreshed}, пропущено {skipped}, не сопоставлено {unmatched}, "
                    "неоднозначно {ambiguous}, закрыто {closed}.".format(source=source, **counts),
                )
        elif action == "send":
            result = send_from_fund(sub)
            messages.info(request, result["reason"] + f" Пакетов: {result['prepared']}.")
        elif action == "match":
            from delayu.models_uzhv import UzhvSaumiMatch
            from delayu.services.uzhv_fund_hub import resolve_match

            match = UzhvSaumiMatch.objects.filter(pk=request.POST.get("match_id"), subsystem=sub).first()
            if match is None:
                messages.error(request, "Строка сопоставления не найдена.")
            else:
                outcome = resolve_match(
                    match,
                    action=(request.POST.get("match_action") or "").strip(),
                    building_id=request.POST.get("building_id"),
                    premise_id=request.POST.get("premise_id"),
                    address=(request.POST.get("address") or "").strip(),
                    number=(request.POST.get("number") or "").strip(),
                    reason=(request.POST.get("reason") or "").strip(),
                )
                if outcome in ("linked", "created", "skipped"):
                    messages.success(request, "Строка сопоставления закрыта.")
                else:
                    messages.error(request, "Строку сопоставления закрыть не удалось.")
        else:
            messages.error(request, "Неизвестное действие обмена.")
        return redirect("uzhv-fund-exchange")

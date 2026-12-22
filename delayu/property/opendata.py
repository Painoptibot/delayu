"""Открытые сведения контура «АИС Имущество» — без авторизации."""

import json

from django.conf import settings
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.utils import timezone

from delayu.models import Subsystem, SubsystemModule
from delayu.models_property import PropertyObject
from delayu.services import property_opendata as od
from delayu.views_auth import AuthView

TABS = {
    "smp": ("Перечень имущества для поддержки МСП", "perechen_msp", od.SMP_COLUMNS),
    "registry": ("Реестр муниципального имущества", "reestr_imushchestva", od.COLUMNS),
    "map": ("Карта", "karta", ()),
}


class OpenDataView(AuthView):
    template_name = "property/opendata.html"

    def get_subsystem(self):
        subsystem = Subsystem.objects.filter(code=self.kwargs["subsystem_code"]).first()
        if subsystem is None or not SubsystemModule.objects.filter(subsystem=subsystem, module__code="P01", enabled=True).exists():
            raise Http404
        return subsystem

    def get(self, request, *args, **kwargs):
        self.subsystem = self.get_subsystem()
        self.tab = request.GET.get("tab") if request.GET.get("tab") in TABS else "smp"
        self.day = timezone.localdate()
        title, slug, columns = TABS[self.tab]
        fmt = request.GET.get("format")
        if fmt == "geojson":
            reg = (request.GET.get("reg") or "").strip()
            collection, _counts = od.map_collection(self.subsystem, self.day, reg_number=reg)
            if reg and not collection["features"]:
                raise Http404
            if reg or request.GET.get("download"):
                safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (reg or "reestr"))
                response = HttpResponse(json.dumps(collection, ensure_ascii=False),
                                        content_type="application/geo+json; charset=utf-8")
                response["Content-Disposition"] = f'attachment; filename="{safe}.geojson"'
                return response
            return JsonResponse(collection, json_dumps_params={"ensure_ascii": False})
        if self.tab == "map":
            _collection, self.map_counts = od.map_collection(self.subsystem, self.day)
            self.all_rows = []
            return super().get(request, *args, **kwargs)
        rows = self.rows()
        if fmt == "csv":
            return self.file(od.to_csv(rows, columns), f"{slug}_{self.day:%Y%m%d}.csv", "text/csv; charset=utf-8")
        if fmt == "json":
            content = od.to_json(rows, columns, title=title, day=self.day, publisher=self.publisher())
            return self.file(content, f"{slug}_{self.day:%Y%m%d}.json", "application/json; charset=utf-8")
        self.all_rows = rows
        return super().get(request, *args, **kwargs)

    def rows(self):
        if self.tab == "smp":
            return od.smp_list(self.subsystem, self.day)
        return od.registry(self.subsystem, self.day, q=(self.request.GET.get("q") or "").strip(),
                           kind=self.request.GET.get("kind", ""))

    def publisher(self) -> str:
        return self.subsystem.name

    @staticmethod
    def file(content: bytes, filename: str, content_type: str) -> HttpResponse:
        response = HttpResponse(content, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        page = Paginator(self.all_rows, 100).get_page(self.request.GET.get("page"))
        query = self.request.GET.copy()
        query.pop("page", None)
        ctx.update(
            page_title=f"{TABS[self.tab][0]} — открытые сведения", subsystem=self.subsystem, tab=self.tab, tabs=TABS,
            page_obj=page, paginator=page.paginator, is_paginated=page.has_other_pages(), rows=page.object_list, total=len(self.all_rows), day=self.day, publisher=self.publisher(),
            filters=self.request.GET, kinds=PropertyObject.Kind.choices, query_string=query.urlencode(),
            has_customizer=False, map_counts=getattr(self, "map_counts", None),
            public_layers=[
                {"code": code, "label": label, "color": color, "count": (getattr(self, "map_counts", None) or {}).get(code, 0)}
                for code, label, color in od.PUBLIC_LAYERS
            ],
            yandex_key=getattr(settings, "YANDEX_MAPS_API_KEY", ""),
        )
        return ctx

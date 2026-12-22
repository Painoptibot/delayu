"""Перечень объектов недвижимости, налоговая база которых определяется как кадастровая стоимость (ст. 378.2 НК РФ).

Перечень утверждает субъект РФ; департамент сверяет его с реестром: муниципальные объекты в перечне (налог
учреждений и МУП, ставка в расчёте арендной платы) и строки, не найденные в реестре. Загрузка — XLSX или CSV
с колонками «№», «Кадастровый номер», «Адрес».
"""

from __future__ import annotations

import csv
import io
import re

from django.db import transaction

from delayu.models_property import PropertyObject
from delayu.models_property_special import TaxListEntry, TaxListImport

CAD_RE = re.compile(r"\d{2}:\d{2}:\d{6,7}:\d+")


class TaxListError(ValueError):
    pass


def _rows(content: bytes, filename: str) -> list[list[str]]:
    if filename.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:
            raise TaxListError(f"Файл не читается как XLSX: {exc}") from exc
        return [[("" if v is None else str(v)).strip() for v in row] for row in wb.active.iter_rows(values_only=True)]
    text = content.decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t") if text.strip() else csv.excel
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), dialect)]


@transaction.atomic
def load(subsystem, *, year: int, act: str, content: bytes, filename: str, user=None) -> TaxListImport:
    rows = _rows(content, filename)
    entries = []
    for row in rows:
        cad = next((m.group(0) for cell in row for m in [CAD_RE.search(cell)] if m), None)
        if not cad:
            continue
        address = max((c for c in row if c and not CAD_RE.search(c) and not c.isdigit()), key=len, default="")
        entries.append((cad, address[:1024]))
    if not entries:
        raise TaxListError("В файле не найдено ни одного кадастрового номера")
    TaxListImport.objects.filter(subsystem=subsystem, year=year).delete()
    source = TaxListImport.objects.create(subsystem=subsystem, year=year, act=act, file_name=filename[:255],
                                          total=len(entries), author=user)
    objects = {}
    for obj in PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE,
                                             cadastral_number__in=[c for c, _ in entries]).order_by("pk"):
        objects.setdefault(obj.cadastral_number, obj)
    TaxListEntry.objects.bulk_create([
        TaxListEntry(source=source, row=i, cadastral_number=cad, address=address, object=objects.get(cad))
        for i, (cad, address) in enumerate(entries, start=1)
    ])
    source.matched = sum(1 for cad, _ in entries if cad in objects)
    source.save(update_fields=["matched"])
    return source


def report_xlsx(source: TaxListImport) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Муниципальные в перечне"
    ws.append(["№ в перечне", "Кадастровый номер", "Реестровый номер", "Объект", "Правообладатель", "Казна"])
    for e in source.entries.filter(object__isnull=False).select_related("object", "object__holder"):
        o = e.object
        ws.append([e.row, e.cadastral_number, o.reg_number, o.name, o.holder.name if o.holder else "",
                   "да" if o.in_treasury else "нет"])
    other = wb.create_sheet("Прочие объекты перечня")
    other.append(["№ в перечне", "Кадастровый номер", "Адрес"])
    for e in source.entries.filter(object__isnull=True):
        other.append([e.row, e.cadastral_number, e.address])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

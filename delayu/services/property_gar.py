"""ГАР ФИАС: загрузка выгрузки ФНС по региону, поиск адреса, привязка адресов объектов реестра.

Выгрузка ГАР (gar_xml) — архив с файлами AS_ADDR_OBJ_*, AS_HOUSES_*, AS_STEADS_*
и AS_ADM_HIERARCHY_* в каталоге региона. Берутся актуальные записи (ISACTUAL=1);
полный адрес собирается по административной иерархии. Повторная загрузка
обновляет записи по OBJECTID; при полной выгрузке отсутствующие в ней объекты
региона помечаются неактуальными.
"""

from __future__ import annotations

import io
import re
import uuid
import zipfile
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from lxml import etree

from delayu.models_property import PropertyObject
from delayu.models_property_integrations import GarImport, GarObject
from delayu.services import property_history
from delayu.services.property_objects import change_object

CHUNK = 5000
_POSTFIX_TYPES = {"край", "обл", "обл.", "область", "респ", "респ.", "ао", "округ", "р-н", "район"}
_HOUSE_TYPES = {"1": "влд.", "2": "д.", "3": "двлд.", "4": "гараж", "5": "зд.", "6": "шахта", "7": "стр.", "8": "соор.",
                "9": "литера", "10": "к.", "14": "ОНС"}
_ADD_TYPES = {"1": "к.", "2": "стр.", "3": "соор.", "4": "литера"}
_FILE_RE = re.compile(r"AS_(ADDR_OBJ|HOUSES|STEADS|ADM_HIERARCHY)_(\d{8})_[^/\\]*\.XML$", re.IGNORECASE)


class GarError(ValueError):
    pass


def normalize(value: str) -> str:
    value = (value or "").lower().replace("ё", "е")
    value = re.sub(r"\b(российская федерация|россия|краснодарский край|край)\b", " ", value)
    value = re.sub(r"\b(г|ул|д|зд|стр|соор|пом|кв|пр-кт|пер|влд|мкр|туп|проезд|б-р|ш|наб|пл|к|корп)\.?(?=\s|,|$)",
                   " ", value)
    value = re.sub(r"\b(город|улица|дом|здание|строение|помещение|квартира|проспект|переулок|бульвар)\b", " ", value)
    value = re.sub(r"\b\d{6}\b", " ", value)
    return " ".join(re.sub(r"[^\w/]+", " ", value).split())


def _type_name(type_name: str, name: str) -> str:
    t = (type_name or "").strip()
    if not t:
        return name
    if t.lower() in _POSTFIX_TYPES:
        return f"{name} {t}"
    if len(t) <= 4 and "-" not in t and not t.endswith("."):
        t += "."
    return f"{t} {name}"


@dataclass
class _Rec:
    objectid: int
    guid: str
    kind: str
    level: int
    name: str
    type_name: str
    label: str
    active: bool


def _iter(stream, tag: str):
    for _, el in etree.iterparse(stream, events=("end",), tag=tag, resolve_entities=False, no_network=True,
                                 huge_tree=True):
        yield dict(el.attrib)
        el.clear()
        while el.getprevious() is not None:
            del el.getparent()[0]


def _house_label(a: dict) -> str:
    label = f"{_HOUSE_TYPES.get(a.get('HOUSETYPE', '2'), 'д.')} {a.get('HOUSENUM', '')}".strip()
    for num, typ in (("ADDNUM1", "ADDTYPE1"), ("ADDNUM2", "ADDTYPE2")):
        if a.get(num):
            label += f", {_ADD_TYPES.get(a.get(typ, '1'), 'к.')} {a[num]}"
    return label


def read_archive(content, region: str) -> tuple[dict[int, _Rec], dict[int, int], str]:
    """content — байты архива или путь к файлу (полный архив ФНС читается с диска)."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(content) if isinstance(content, bytes) else content)
    except zipfile.BadZipFile as exc:
        raise GarError("Файл не является ZIP-архивом выгрузки ГАР") from exc
    records: dict[int, _Rec] = {}
    parents: dict[int, int] = {}
    version = ""
    members = []
    for info in archive.infolist():
        match = _FILE_RE.search(info.filename.replace("\\", "/").rsplit("/", 1)[-1])
        if not match:
            continue
        folder = info.filename.replace("\\", "/").rsplit("/", 1)[0] if "/" in info.filename.replace("\\", "/") else ""
        if folder and folder.rsplit("/", 1)[-1] not in (region, ""):
            continue
        members.append((match.group(1).upper(), info))
        version = max(version, match.group(2))
    kinds = {kind for kind, _ in members}
    if "ADDR_OBJ" not in kinds or "ADM_HIERARCHY" not in kinds:
        raise GarError(f"В архиве нет файлов AS_ADDR_OBJ и AS_ADM_HIERARCHY для региона {region}")
    for kind, info in members:
        with archive.open(info) as stream:
            if kind == "ADDR_OBJ":
                for a in _iter(stream, "OBJECT"):
                    if a.get("ISACTUAL") != "1":
                        continue
                    name, typ = a.get("NAME", ""), a.get("TYPENAME", "")
                    records[int(a["OBJECTID"])] = _Rec(int(a["OBJECTID"]), a.get("OBJECTGUID", ""), GarObject.Kind.ADDR,
                                                       int(a.get("LEVEL") or 0), name, typ, _type_name(typ, name),
                                                       a.get("ISACTIVE") == "1")
            elif kind == "HOUSES":
                for a in _iter(stream, "HOUSE"):
                    if a.get("ISACTUAL") != "1":
                        continue
                    label = _house_label(a)
                    records[int(a["OBJECTID"])] = _Rec(int(a["OBJECTID"]), a.get("OBJECTGUID", ""), GarObject.Kind.HOUSE,
                                                       10, a.get("HOUSENUM", ""), "", label, a.get("ISACTIVE") == "1")
            elif kind == "STEADS":
                for a in _iter(stream, "STEAD"):
                    if a.get("ISACTUAL") != "1":
                        continue
                    records[int(a["OBJECTID"])] = _Rec(int(a["OBJECTID"]), a.get("OBJECTGUID", ""), GarObject.Kind.STEAD,
                                                       9, a.get("NUMBER", ""), "з/у", f"з/у {a.get('NUMBER', '')}",
                                                       a.get("ISACTIVE") == "1")
            else:
                for a in _iter(stream, "ITEM"):
                    if a.get("ISACTIVE") == "1" and a.get("PARENTOBJID"):
                        parents[int(a["OBJECTID"])] = int(a["PARENTOBJID"])
    return records, parents, version


def _full_addresses(records: dict[int, _Rec], parents: dict[int, int]) -> dict[int, str]:
    cache: dict[int, str] = {}

    def full(oid: int, depth: int = 0) -> str:
        if oid in cache:
            return cache[oid]
        rec = records.get(oid)
        if rec is None or depth > 20:
            return ""
        parent = parents.get(oid)
        prefix = full(parent, depth + 1) if parent else ""
        cache[oid] = f"{prefix}, {rec.label}" if prefix else rec.label
        return cache[oid]

    return {oid: full(oid) for oid in records}


def import_archive(content, *, file_name: str, region: str = "23", full: bool = True, user=None) -> GarImport:
    records, parents, version = read_archive(content, region)
    addresses = _full_addresses(records, parents)
    existing = dict(GarObject.objects.filter(region=region).values_list("objectid", "pk"))
    log = GarImport(region=region, file_name=file_name[:255], version=version, author=user)
    rows = []
    for oid, rec in records.items():
        address = addresses[oid][:1024]
        rows.append(GarObject(region=region, kind=rec.kind, objectid=oid, guid=rec.guid, parent_objectid=parents.get(oid),
                              level=rec.level, name=rec.name[:255], type_name=rec.type_name[:64], full_address=address,
                              search=normalize(address)[:1024], is_active=rec.active))
        if oid in existing:
            log.updated += 1
        else:
            log.created += 1
    with transaction.atomic():
        for start in range(0, len(rows), CHUNK):
            GarObject.objects.bulk_create(
                rows[start:start + CHUNK], update_conflicts=True, unique_fields=["objectid"],
                update_fields=["region", "kind", "guid", "parent_objectid", "level", "name", "type_name", "full_address",
                               "search", "is_active", "updated_at"],
            )
        if full:
            gone = set(existing) - set(records)
            for start in range(0, len(gone), CHUNK):
                ids = list(gone)[start:start + CHUNK]
                log.deactivated += GarObject.objects.filter(objectid__in=ids, is_active=True).update(
                    is_active=False, updated_at=timezone.now())
        log.protocol = (f"Записей: {len(records)}; связей иерархии: {len(parents)}; "
                        f"без родителя: {sum(1 for oid in records if oid not in parents and records[oid].level > 1)}")
        log.save()
    return log


# --- поиск и привязка --------------------------------------------------------------------------------

def search(query: str, *, region: str = "23", limit: int = 20):
    tokens = normalize(query).split()
    if not tokens:
        return GarObject.objects.none()
    cond = Q()
    for token in tokens[:6]:
        cond &= Q(search__contains=token)
    return (GarObject.objects.filter(cond, region=region, is_active=True)
            .order_by("-level", "full_address")[:limit])


def match(address: str, *, region: str = "23", land: bool = False) -> tuple[GarObject | None, str]:
    """Самый точный объект ГАР, ключ которого — начало нормализованного адреса.

    Для земельного участка сначала ищется участок ГАР («з/у» перед номером).
    """
    tokens = normalize(address).split()
    if land and "з/у" not in tokens:
        for size in range(len(tokens), 2, -1):
            key = " ".join([*tokens[:size - 1], "з/у", tokens[size - 1]])
            stead = GarObject.objects.filter(region=region, is_active=True, kind=GarObject.Kind.STEAD, search=key)
            if stead.count() == 1:
                return stead.first(), ""
    for size in range(len(tokens), 1, -1):
        key = " ".join(tokens[:size])
        found = list(GarObject.objects.filter(region=region, is_active=True, search=key).order_by("-level")[:3])
        if not found:
            continue
        top = [g for g in found if g.level == found[0].level]
        if len(top) > 1:
            return None, "несколько адресов ГАР с одинаковым написанием"
        return top[0], ""
    return None, "адрес не найден в ГАР"


def bind(obj: PropertyObject, gar: GarObject, *, user=None, replace_address: bool = False) -> PropertyObject:
    with transaction.atomic():
        PropertyObject.objects.filter(pk=obj.pk).update(gar_guid=gar.guid)
        obj.gar_guid = gar.guid
        if replace_address and obj.address != gar.full_address and obj.status == PropertyObject.Status.ACTIVE:
            try:
                change_object(obj, fields={"address": gar.full_address}, attrs={}, effective=timezone.localdate(),
                              author=user, note="Адрес приведён к ГАР")
            except property_history.HistoryError as exc:
                raise GarError(str(exc)) from exc
            obj.refresh_from_db()
    return obj


K = PropertyObject.Kind
ADDRESSED_KINDS = (K.LAND, K.BUILDING, K.STRUCTURE, K.UNFINISHED, K.ENK, K.PREMISE, K.PARKING)


def unbound(subsystem):
    return (PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE, gar_guid="",
                                          kind__in=ADDRESSED_KINDS)
            .exclude(address="").order_by("reg_number"))


def suggestions(subsystem, *, region: str = "23", limit: int = 100) -> list[dict]:
    rows = []
    for obj in unbound(subsystem)[:limit]:
        gar, reason = match(obj.address, region=region, land=obj.kind == PropertyObject.Kind.LAND)
        rows.append({"object": obj, "gar": gar, "reason": reason})
    return rows


def auto_bind(subsystem, *, region: str = "23", user=None) -> dict:
    result = {"bound": 0, "skipped": 0}
    for obj in unbound(subsystem).iterator(chunk_size=500):
        gar, _ = match(obj.address, region=region, land=obj.kind == PropertyObject.Kind.LAND)
        if gar is None:
            result["skipped"] += 1
            continue
        bind(obj, gar, user=user)
        result["bound"] += 1
    return result


def by_guid(guids) -> dict[str, GarObject]:
    return {g.guid: g for g in GarObject.objects.filter(guid__in=[g for g in guids if g])}


# --- синтетическая выгрузка для демонстрации ------------------------------------------------------

_DEMO_STREETS = {
    "Демонстрационная": ("1", "3", "5"),
    "Красная": ("100", "122", "137"),
    "Северная": ("310", "324"),
    "Ставропольская": ("75", "107"),
    "Садовая": ("12",),
}


def _guid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"delayu-gar-demo:{name}"))


def demo_archive(region: str = "23", stamp: str = "20261110") -> bytes:
    """Синтетическая выгрузка ГАР: Краснодарский край → г. Краснодар → улицы → дома."""
    objects = [("900000001", "Краснодарский", "край", "1"), ("900000002", "Краснодар", "г", "5")]
    hierarchy = [("900000002", "900000001")]
    houses, steads = [], []
    oid = 900000100
    for street, numbers in _DEMO_STREETS.items():
        oid += 1
        street_id = str(oid)
        objects.append((street_id, street, "ул", "8"))
        hierarchy.append((street_id, "900000002"))
        for number in numbers:
            oid += 1
            houses.append((str(oid), number))
            hierarchy.append((str(oid), street_id))
        if street == "Демонстрационная":
            oid += 1
            steads.append((str(oid), "1"))
            hierarchy.append((str(oid), street_id))

    def doc(root_tag, item_tag, items):
        root = etree.Element(root_tag)
        for attrs in items:
            etree.SubElement(root, item_tag, attrs)
        return etree.tostring(root, encoding="utf-8", xml_declaration=True)

    common = {"ISACTUAL": "1", "ISACTIVE": "1", "STARTDATE": "2020-01-01", "ENDDATE": "2079-06-06"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        suffix = f"{stamp}_{_guid('file')}.XML"
        zf.writestr(f"{region}/AS_ADDR_OBJ_{suffix}", doc("ADDRESSOBJECTS", "OBJECT", [
            {"ID": i, "OBJECTID": i, "OBJECTGUID": _guid(i), "NAME": n, "TYPENAME": t, "LEVEL": lv, **common}
            for i, n, t, lv in objects]))
        zf.writestr(f"{region}/AS_HOUSES_{suffix}", doc("HOUSES", "HOUSE", [
            {"ID": i, "OBJECTID": i, "OBJECTGUID": _guid(i), "HOUSENUM": n, "HOUSETYPE": "2", **common}
            for i, n in houses]))
        zf.writestr(f"{region}/AS_STEADS_{suffix}", doc("STEADS", "STEAD", [
            {"ID": i, "OBJECTID": i, "OBJECTGUID": _guid(i), "NUMBER": n, **common} for i, n in steads]))
        zf.writestr(f"{region}/AS_ADM_HIERARCHY_{suffix}", doc("ITEMS", "ITEM", [
            {"ID": c, "OBJECTID": c, "PARENTOBJID": p, "ISACTIVE": "1"} for c, p in hierarchy]))
    return buf.getvalue()

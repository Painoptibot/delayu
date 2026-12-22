"""Ссылки на постановления администрации и выгрузка текстов из АИС МПА."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger("delayu.uzhv.mpa")

MAX_FILE_BYTES = 25 * 1024 * 1024

_NUM_FIRST = re.compile(
    r"постановлени[а-яё]*\s*№\s*(\d+)\s*от\s*(\d{1,2})[.](\d{1,2})[.](\d{4})",
    re.IGNORECASE,
)
_DATE_FIRST = re.compile(
    r"постановлени[а-яё]*(?:[^.\n]{0,180}?)от\s*(\d{1,2})[.](\d{1,2})[.](\d{4})\s*№\s*(\d+)",
    re.IGNORECASE,
)
_RIK = re.compile(
    r"рик\s*№\s*([0-9][0-9./]*)\s*от\s*(\d{1,2})[.](\d{1,2})[.](\d{4})",
    re.IGNORECASE,
)
_EXTRA = re.compile(
    r"№\s*(\d+)\s*от\s*(\d{1,2})[.](\d{1,2})[.](\d{4})",
    re.IGNORECASE,
)
_FZ_TAIL = re.compile(r"\s*[-–]?\s*фз", re.IGNORECASE)


@dataclass(frozen=True)
class ActCitation:
    kind: str
    number: str
    act_date: date

    @property
    def key(self) -> tuple[str, str, date]:
        return (self.kind, self.number, self.act_date)


def _as_date(day: str, month: str, year: str) -> date | None:
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _not_federal(text: str, end: int) -> bool:
    return _FZ_TAIL.match(text[end : end + 8]) is None


def parse_citations(text: str) -> list[ActCitation]:
    """Номера постановлений и решений РИК из свободного текста."""
    if not text:
        return []
    found: dict[tuple[str, str, date], ActCitation] = {}

    def add(kind: str, number: str, act_date: date | None):
        number = (number or "").strip().strip(".")
        if not number or number in {"0", "б/н"} or act_date is None:
            return
        item = ActCitation(kind, number, act_date)
        found[item.key] = item

    for match in _NUM_FIRST.finditer(text):
        if _not_federal(text, match.end(1)):
            add("post", match.group(1), _as_date(match.group(2), match.group(3), match.group(4)))
    for match in _DATE_FIRST.finditer(text):
        if _not_federal(text, match.end(4)):
            add("post", match.group(4), _as_date(match.group(1), match.group(2), match.group(3)))
    for match in _RIK.finditer(text):
        add("rik", match.group(1), _as_date(match.group(2), match.group(3), match.group(4)))
    if re.search(r"постановлен", text, re.IGNORECASE):
        for match in _EXTRA.finditer(text):
            if _not_federal(text, match.end(1)):
                add("post", match.group(1), _as_date(match.group(2), match.group(3), match.group(4)))
    return list(found.values())


@dataclass
class DecreeGroup:
    kind: str
    number: str
    act_date: date
    title: str
    house_count: int
    document_id: int | None

    @property
    def kind_label(self) -> str:
        return {"post": "Постановление", "rik": "Решение РИК"}.get(self.kind, self.kind)

    @property
    def label(self) -> str:
        return f"{self.kind_label} № {self.number} от {self.act_date:%d.%m.%Y}"


def emergency_decree_groups(subsystem) -> list[DecreeGroup]:
    """Акты, которыми дома признаны аварийными или включены в расселение."""
    from delayu.models_uzhv import MunicipalBuilding, UzhvMpaDocument

    buildings = MunicipalBuilding.objects.filter(subsystem=subsystem).filter(
        Q(condition=MunicipalBuilding.Condition.EMERGENCY)
        | Q(in_resettlement_program=True)
        | Q(notes__icontains="перечень аварийных")
    )
    houses: dict[tuple[str, str, date], set[int]] = {}
    for pk, program, notes in buildings.values_list("pk", "reconstruction_program", "notes").iterator():
        seen: set[tuple[str, str, date]] = set()
        for item in parse_citations(f"{program or ''}\n{notes or ''}"):
            if item.key in seen:
                continue
            seen.add(item.key)
            houses.setdefault(item.key, set()).add(pk)
    if not houses:
        return []
    numbers = {key[1] for key in houses}
    docs = {
        (doc.act_kind, doc.act_number, doc.act_date): doc
        for doc in UzhvMpaDocument.objects.filter(subsystem=subsystem, act_number__in=numbers)
    }
    rows = []
    for key, pks in houses.items():
        kind, number, act_date = key
        doc = docs.get(key)
        rows.append(
            DecreeGroup(
                kind=kind,
                number=number,
                act_date=act_date,
                title=(doc.title if doc else "") or "",
                house_count=len(pks),
                document_id=doc.pk if doc else None,
            )
        )
    rows.sort(key=lambda row: (row.act_date, row.number), reverse=True)
    return rows


def emergency_act_keys(subsystem) -> set[tuple[str, str, date]]:
    return {(row.kind, row.number, row.act_date) for row in emergency_decree_groups(subsystem)}


def without_emergency_decrees(queryset, subsystem):
    """Убирает постановления по аварийности из выборки жилконтроля."""
    keys = emergency_act_keys(subsystem)
    if not keys:
        return queryset
    query = Q()
    for kind, number, act_date in keys:
        query |= Q(act_kind=kind, act_number=number, act_date=act_date)
    return queryset.exclude(query)


class MpaError(Exception):
    pass


class MpaClient:
    def __init__(self):
        self.base = (getattr(settings, "MPA_API_URL", "") or "").rstrip("/")
        self.host = getattr(settings, "MPA_API_HOST", "") or ""
        self.username = getattr(settings, "MPA_API_USERNAME", "") or ""
        self.password = getattr(settings, "MPA_API_PASSWORD", "") or ""
        if not self.base or not self.username or not self.password:
            raise MpaError("Не заданы MPA_API_URL, MPA_API_USERNAME или MPA_API_PASSWORD")
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self._logged_in = False

    def _request(self, path: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
        url = path if path.startswith("http") else self.base + path
        hdrs = {"Host": self.host} if self.host else {}
        if headers:
            hdrs.update(headers)
        req = Request(url, data=data, headers=hdrs)
        try:
            with self.opener.open(req, timeout=40) as resp:
                return resp.read(MAX_FILE_BYTES + 1)
        except HTTPError as exc:
            body = exc.read(500).decode("utf-8", "replace")
            raise MpaError(f"МПА ответила {exc.code}: {body[:200]}") from exc
        except (URLError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise MpaError(f"Нет связи с АИС МПА: {reason}") from exc

    def login(self):
        if self._logged_in:
            return
        body = urlencode(
            {
                "LoginForm[username]": self.username,
                "LoginForm[password]": self.password,
            }
        ).encode()
        raw = self._request(
            "/auth/login",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
        if not payload.get("result"):
            raise MpaError("АИС МПА не приняла учётную запись")
        self._logged_in = True

    def find(self, number: str, act_date: date) -> dict | None:
        self.login()
        stamp = act_date.strftime("%d/%m/%Y")
        query = json.dumps(
            {
                "FREE_NUM": number,
                "DOC_DATE": f"{stamp}:{stamp}",
                "page": 1,
                "limit": 5,
            },
            ensure_ascii=False,
        )
        raw = self._request("/document/list?" + urlencode({"query": query}))
        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
        rows = payload.get("result") or []
        wanted = act_date.isoformat()
        for row in rows:
            if str(row.get("FREE_NUM") or "").strip() != str(number):
                continue
            doc_date = str(row.get("DOC_DATE") or "")[:10]
            if doc_date == wanted:
                return row
        return None

    def document(self, isn: int) -> dict:
        self.login()
        raw = self._request(f"/document/{isn}")
        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
        if isinstance(payload.get("result"), dict):
            return payload["result"]
        return payload

    def download(self, isn: int, file_id: int) -> tuple[bytes, str]:
        self.login()
        raw = self._request(f"/document/{isn}/files/{file_id}")
        meta = json.loads(raw.decode("utf-8", "replace") or "{}")
        url = meta.get("url") or ""
        if not url:
            raise MpaError("У документа нет файла")
        path = url if url.startswith("http") else url
        blob = self._request(path)
        if len(blob) > MAX_FILE_BYTES:
            raise MpaError("Файл больше 25 МБ")
        name = url.rsplit("/", 1)[-1] or f"{isn}.bin"
        return blob, name


def _file_items(doc: dict) -> list[dict]:
    return [item for item in (doc.get("REF_FILE_List") or []) if item.get("ISN_REF_FILE")]


def collect_citations(subsystem) -> list[ActCitation]:
    from delayu.models import HousingContract, MunicipalBuilding

    found: dict[tuple[str, str, date], ActCitation] = {}
    buildings = MunicipalBuilding.objects.filter(subsystem=subsystem).values_list(
        "reconstruction_program", "notes"
    )
    for program, notes in buildings.iterator():
        for item in parse_citations(f"{program or ''}\n{notes or ''}"):
            found[item.key] = item
    contracts = HousingContract.objects.filter(subsystem=subsystem).values_list("notes", flat=True)
    for notes in contracts.iterator():
        for item in parse_citations(notes or ""):
            found[item.key] = item
    return sorted(found.values(), key=lambda item: item.act_date, reverse=True)


def bindings_for_documents(subsystem, documents, with_rows: bool = False) -> dict[int, dict]:
    """Дома и договоры, в тексте которых есть то же постановление."""
    from delayu.models import HousingContract, MunicipalBuilding

    docs = list(documents)
    by_key = {(doc.act_kind, doc.act_number, doc.act_date): doc.pk for doc in docs}
    result = {
        doc.pk: {"buildings": [], "contracts": [], "building_count": 0, "contract_count": 0}
        for doc in docs
    }
    numbers = {doc.act_number for doc in docs if doc.act_number}
    if not by_key or not numbers:
        return result

    number_filter = Q()
    for number in numbers:
        number_filter |= Q(reconstruction_program__icontains=number) | Q(notes__icontains=number)
    buildings = MunicipalBuilding.objects.filter(subsystem=subsystem).filter(number_filter)
    for building in buildings.iterator():
        text = f"{building.reconstruction_program or ''}\n{building.notes or ''}"
        matched = set()
        for item in parse_citations(text):
            pk = by_key.get(item.key)
            if pk is None or pk in matched:
                continue
            matched.add(pk)
            result[pk]["building_count"] += 1
            if with_rows:
                result[pk]["buildings"].append(building)

    contract_filter = Q()
    for number in numbers:
        contract_filter |= Q(notes__icontains=number)
    contracts = (
        HousingContract.objects.filter(subsystem=subsystem)
        .filter(contract_filter)
        .select_related("citizen")
    )
    for contract in contracts.iterator():
        matched = set()
        for item in parse_citations(contract.notes or ""):
            pk = by_key.get(item.key)
            if pk is None or pk in matched:
                continue
            matched.add(pk)
            result[pk]["contract_count"] += 1
            if with_rows:
                result[pk]["contracts"].append(contract)
    return result


def documents_for_text(subsystem, *texts: str):
    from delayu.models import UzhvMpaDocument

    found: dict[tuple[str, str, date], ActCitation] = {}
    for text in texts:
        for item in parse_citations(text or ""):
            found[item.key] = item
    if not found:
        return []
    query = Q()
    for item in found.values():
        query |= Q(act_kind=item.kind, act_number=item.number, act_date=item.act_date)
    return list(
        UzhvMpaDocument.objects.filter(query, subsystem=subsystem, status=UzhvMpaDocument.Status.FOUND)
        .exclude(file="")
        .prefetch_related("files")
        .order_by("-act_date")
    )


def _known_keys(subsystem, citations: list[ActCitation]) -> set[tuple[str, str, date]]:
    from delayu.models import UzhvMpaDocument

    if not citations:
        return set()
    query = Q()
    for item in citations:
        query |= Q(act_kind=item.kind, act_number=item.number, act_date=item.act_date)
    return set(
        UzhvMpaDocument.objects.filter(query, subsystem=subsystem).values_list(
            "act_kind", "act_number", "act_date"
        )
    )


def remember_existing_citations(subsystem) -> int:
    """Запомнить названия, которые уже есть в контуре, и не скачивать их пачкой."""
    from delayu.models import UzhvMpaDocument

    citations = collect_citations(subsystem)
    known = _known_keys(subsystem, citations)
    created = 0
    for item in citations:
        if item.key in known:
            continue
        UzhvMpaDocument.objects.create(
            subsystem=subsystem,
            act_kind=item.kind,
            act_number=item.number,
            act_date=item.act_date,
            status=UzhvMpaDocument.Status.NOTED,
        )
        known.add(item.key)
        created += 1
    return created


def _store_files(row, client: MpaClient, isn: int, full: dict) -> int:
    from delayu.models import UzhvMpaDocumentFile

    saved = 0
    for item in _file_items(full):
        file_id = int(item["ISN_REF_FILE"])
        if UzhvMpaDocumentFile.objects.filter(document=row, mpa_file_id=file_id).exists():
            continue
        blob, name = client.download(isn, file_id)
        original = str(item.get("DESCRIPTION") or name)[:255]
        stored = UzhvMpaDocumentFile(document=row, mpa_file_id=file_id, original_name=original)
        stored.file.save(original or name, ContentFile(blob), save=True)
        saved += 1
        if not row.file:
            row.file.save(original or name, ContentFile(blob), save=False)
            row.original_name = original
    return saved


def _pull(row, client: MpaClient, now) -> tuple[str, int]:
    from delayu.models import UzhvMpaDocument

    hit = client.find(row.act_number, row.act_date)
    if not hit:
        row.status = UzhvMpaDocument.Status.MISSING
        row.error_message = ""
        row.mpa_isn = None
        row.checked_at = now
        row.save()
        return "missing", 0
    isn = int(hit["ISN_DOC"])
    full = client.document(isn)
    row.mpa_isn = isn
    row.title = str(hit.get("ANNOTAT") or full.get("ANNOTAT") or "")[:500]
    row.status = UzhvMpaDocument.Status.FOUND
    row.error_message = ""
    row.checked_at = now
    row.save()
    saved = _store_files(row, client, isn, full)
    row.save()
    return "found", saved


def fetch_citations(subsystem, citations: list[ActCitation]) -> dict:
    """Проверить в АИС МПА только новые названия и скачать файлы, если акт есть."""
    from delayu.models import UzhvMpaDocument

    known = _known_keys(subsystem, citations)
    due = [item for item in citations if item.key not in known]
    stats = {"citations": len(citations), "checked": 0, "found": 0, "missing": 0, "errors": 0, "files": 0}
    if not due:
        return stats
    client = MpaClient()
    now = timezone.now()
    for item in due:
        stats["checked"] += 1
        row = UzhvMpaDocument(
            subsystem=subsystem,
            act_kind=item.kind,
            act_number=item.number,
            act_date=item.act_date,
        )
        try:
            status, saved = _pull(row, client, now)
        except (MpaError, KeyError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("mpa sync %s %s: %s", item.number, item.act_date, exc)
            row.status = UzhvMpaDocument.Status.ERROR
            row.error_message = str(exc)[:500]
            row.checked_at = now
            row.save()
            status, saved = "errors", 0
        stats[status] += 1
        stats["files"] += saved
        known.add(item.key)
    return stats


def backfill_catalog(subsystem):
    """Проверить уже известные названия контура в АИС МПА и скачать найденные файлы."""
    from delayu.models import UzhvMpaDocument

    ids = list(
        UzhvMpaDocument.objects.filter(
            subsystem=subsystem,
            status__in=(UzhvMpaDocument.Status.NOTED, UzhvMpaDocument.Status.ERROR),
        )
        .order_by("-act_date", "act_number")
        .values_list("pk", flat=True)
    )
    client = MpaClient()
    now = timezone.now()
    stats = {"queued": len(ids), "checked": 0, "found": 0, "missing": 0, "errors": 0, "files": 0}
    for pk in ids:
        row = UzhvMpaDocument.objects.get(pk=pk)
        stats["checked"] += 1
        try:
            status, saved = _pull(row, client, now)
        except (MpaError, KeyError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("mpa backfill %s %s: %s", row.act_number, row.act_date, exc)
            row.status = UzhvMpaDocument.Status.ERROR
            row.error_message = str(exc)[:500]
            row.checked_at = now
            row.save()
            status, saved = "errors", 0
        stats[status] += 1
        stats["files"] += saved
        yield stats, row


def fetch_new_names(subsystem, *texts: str) -> dict:
    found: dict[tuple[str, str, date], ActCitation] = {}
    for text in texts:
        for item in parse_citations(text or ""):
            found[item.key] = item
    return fetch_citations(subsystem, list(found.values()))


def sync_mpa_documents(subsystem) -> dict:
    """Найти в контуре названия, которых ещё не проверяли, и спросить АИС МПА."""
    citations = collect_citations(subsystem)
    stats = fetch_citations(subsystem, citations)
    stats["citations"] = len(citations)
    return stats

"""Перенос данных из ПК SAUMI: extract → stage → transform → load → verify.

Источник читается как есть в staging-схему PostgreSQL (`saumi_stage`), преобразуется по маппингу
(`docs/property/migration/mapping.json`) и загружается в модели контура. Повторный прогон идемпотентен:
ключ SAUMI сопоставляется с записью через `LegacyIdMap`, неизменённые строки (тот же хэш) пропускаются.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.utils import timezone

from delayu.models_property import (
    PropertyAttachment,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyValue,
    PropertyVersion,
)
from delayu.models_property_contracts import (
    FinancialObligation,
    LeaseContract,
    LeaseContractObject,
    ObligationTerms,
    PenaltyRule,
    PropertyAccrual,
)
from delayu.models_property_migration import LegacyIdMap, MigrationIssue, MigrationRun
from delayu.services.property_registry import CADASTRAL_RE, KIND_SUBSECTION, kind_attrs
from delayu.services.property_saumi_source import CsvSource, SourceError, open_source

STAGES = ("extract", "stage", "transform", "load", "verify")
ENTITY_ORDER = ("subject", "object", "version", "right", "value", "contract", "contract_object", "balance", "file")
DEFAULT_MAPPING = Path(settings.BASE_DIR) / "docs" / "property" / "migration" / "mapping.json"
BATCH = 2000
SCHEMA = "saumi_stage"
NOTE = "Перенос из ПК SAUMI"
DATE_FORMATS = ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%b-%y")
TRUE = {"1", "y", "yes", "д", "да", "true", "t", "истина"}
FALSE = {"0", "n", "no", "н", "нет", "false", "f", "ложь"}
TRANSFORMS = {"str", "digits", "upper", "date", "decimal", "int", "bool"}


class MigrationError(ValueError):
    pass


# --- маппинг ------------------------------------------------------------------------------

def load_mapping(path: str | Path | None = None) -> dict:
    path = Path(path or DEFAULT_MAPPING)
    try:
        mapping = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MigrationError(f"Не удалось прочитать маппинг {path}: {exc}") from exc
    validate_mapping(mapping)
    return mapping


def validate_mapping(mapping: dict) -> None:
    dictionaries = mapping.get("dictionaries", {})
    known = {e.get("entity") for e in mapping.get("entities", [])}
    problems = []
    for e in mapping.get("entities", []):
        name = e.get("entity")
        if name not in ENTITY_ORDER:
            problems.append(f"неизвестная сущность «{name}»")
            continue
        for key in ("table", "key", "fields"):
            if not e.get(key):
                problems.append(f"{name}: не задано «{key}»")
        for target, spec in (e.get("fields") or {}).items():
            if not spec.get("column"):
                problems.append(f"{name}.{target}: не задан столбец")
            if spec.get("dict") and spec["dict"] not in dictionaries:
                problems.append(f"{name}.{target}: нет справочника «{spec['dict']}»")
            if spec.get("ref") and spec["ref"] not in known:
                problems.append(f"{name}.{target}: ссылка на отсутствующую сущность «{spec['ref']}»")
            if spec.get("transform", "str") not in TRANSFORMS:
                problems.append(f"{name}.{target}: неизвестное преобразование «{spec['transform']}»")
        for field in e.get("required", []):
            if field not in (e.get("fields") or {}):
                problems.append(f"{name}: обязательное поле «{field}» не сопоставлено")
    if problems:
        raise MigrationError("Ошибки маппинга: " + "; ".join(problems))


def entities_in_order(mapping: dict, only: list[str] | None = None) -> list[dict]:
    by_name = {e["entity"]: e for e in mapping["entities"]}
    return [by_name[n] for n in ENTITY_ORDER if n in by_name and (not only or n in only)]


def _parse_date(text: str) -> date:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007
        except ValueError:
            continue
    raise ValueError(f"дата «{text}» не распознана")


def convert(raw: str | None, spec: dict, dictionaries: dict):
    """Значение для JSON: даты — ISO, суммы — строка; ошибка — ValueError с текстом для протокола."""
    text = (raw or "").strip()
    if text == "":
        return spec.get("default")
    if spec.get("dict"):
        table = dictionaries[spec["dict"]]
        if text in table:
            return table[text]
        if text.upper() in table:
            return table[text.upper()]
        raise ValueError(f"значения «{text}» нет в справочнике {spec['dict']}")
    if spec.get("ref"):
        return text
    kind = spec.get("transform", "str")
    if kind == "digits":
        return re.sub(r"\D", "", text)
    if kind == "upper":
        return text.upper()
    if kind == "date":
        return _parse_date(text).isoformat()
    if kind == "decimal":
        try:
            return format(Decimal(text.replace(" ", "").replace("\u00a0", "").replace(",", ".")).normalize(), "f")
        except InvalidOperation as exc:
            raise ValueError(f"число «{text}» не распознано") from exc
    if kind == "int":
        try:
            return int(Decimal(text.replace(",", ".")))
        except InvalidOperation as exc:
            raise ValueError(f"целое «{text}» не распознано") from exc
    if kind == "bool":
        low = text.lower()
        if low in TRUE:
            return True
        if low in FALSE:
            return False
        raise ValueError(f"признак «{text}» не распознан")
    return text


def row_hash(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _dec(value) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value))


def _day(value) -> date | None:
    return None if value in (None, "") else date.fromisoformat(value)


# --- проверки строк по сущностям --------------------------------------------------------------

def _check(entity: str, data: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    if entity == "subject":
        inn = data.get("inn") or ""
        if inn and len(inn) not in (10, 12):
            warnings.append(f"ИНН «{inn}» не 10 и не 12 цифр")
        if data.get("kind") in ("legal", "entrepreneur") and not inn:
            warnings.append("нет ИНН")
    elif entity == "object":
        kind = data.get("kind")
        if kind and kind not in KIND_SUBSECTION:
            errors.append(f"вид объекта «{kind}» не поддерживается")
        cad = data.get("cadastral_number") or ""
        if cad and not CADASTRAL_RE.match(cad):
            warnings.append(f"кадастровый номер «{cad}» не по формату")
        if data.get("excluded_at") and data.get("included_at") and data["excluded_at"] < data["included_at"]:
            errors.append("дата исключения раньше даты включения")
        for key, value in data.items():
            if (key.startswith("attrs.") and value not in (None, "") and kind in KIND_SUBSECTION
                    and key[6:] not in {a.code for a in kind_attrs(kind)}):
                warnings.append(f"атрибут {key[6:]} не предусмотрен для вида «{kind}», не переносится")
    elif entity == "contract":
        if data.get("date_to") and data.get("date_from") and data["date_to"] < data["date_from"]:
            errors.append("окончание договора раньше начала")
        if data.get("kind") not in ("free_use",) and data.get("annual_amount") in (None, ""):
            warnings.append("не указан годовой размер платы")
    elif entity == "right":
        if data.get("date_to") and data.get("date_from") and data["date_to"] < data["date_from"]:
            errors.append("окончание права раньше начала")
    return errors, warnings


# --- прогон ---------------------------------------------------------------------------------

def _ident(name: str) -> str:
    if not re.match(r"^[a-z0-9_]+$", name):
        raise MigrationError(f"Недопустимое имя: {name}")
    return f'{SCHEMA}."{name}"'


class Pipeline:
    def __init__(self, run: MigrationRun, *, mapping: dict, source=None, source_spec: str = "", user=None,
                 entities: list[str] | None = None, files_root: str = ""):
        self.run = run
        self.subsystem = run.subsystem
        self.mapping = mapping
        self.dictionaries = mapping.get("dictionaries", {})
        self.user = user
        self.only = entities
        self.files_root = files_root
        self._source = source
        self.source_spec = source_spec or run.source
        self._issues: list[MigrationIssue] = []
        self.maps: dict[str, dict[str, tuple[int, str]]] = {}
        self.sid = self.subsystem.pk

    # служебное
    @property
    def source(self):
        if self._source is None:
            self._source = open_source(self.source_spec, encoding=self.mapping.get("encoding", "utf-8"),
                                       delimiter=self.mapping.get("delimiter", ";"), files_root=self.files_root)
        return self._source

    @property
    def workdir(self) -> Path:
        return Path(settings.MEDIA_ROOT) / "property_migration" / self.subsystem.code / f"run_{self.run.number}"

    def stage_source(self):
        if self.run.source_kind == MigrationRun.SourceKind.ORACLE:
            return CsvSource(self.workdir, encoding="utf-8", delimiter=";")
        return self.source

    def log(self, text: str) -> None:
        self.run.log += f"{timezone.localtime():%d.%m.%Y %H:%M:%S} {text}\n"
        self.run.save(update_fields=["log"])

    def issue(self, stage, entity, legacy_id, message, level=MigrationIssue.Level.ERROR):
        self._issues.append(MigrationIssue(run=self.run, stage=stage, entity=entity, legacy_id=str(legacy_id)[:64],
                                           level=level, message=message[:1024]))

    def flush_issues(self):
        if self._issues:
            MigrationIssue.objects.bulk_create(self._issues)
            self._issues = []

    def stat(self, entity, key, value=1):
        bucket = self.run.stats.setdefault(entity, {})
        bucket[key] = bucket.get(key, 0) + value

    def entities(self):
        return entities_in_order(self.mapping, self.only)

    def stage_table(self, entity: dict) -> str:
        return _ident(f"s{self.sid}_{entity['entity']}")

    def result_table(self, entity_name: str) -> str:
        return _ident(f"t{self.sid}_{entity_name}")

    def execute(self, stages=STAGES) -> MigrationRun:
        try:
            for stage in STAGES:
                if stage not in stages:
                    continue
                started = time.monotonic()
                self.log(f"Этап {stage}: начало")
                getattr(self, f"do_{stage}")()
                self.flush_issues()
                elapsed = round(time.monotonic() - started, 2)
                self.run.timings[stage] = elapsed
                if stage not in self.run.stages_done:
                    self.run.stages_done.append(stage)
                self.run.save(update_fields=["timings", "stages_done", "stats", "verify"])
                self.log(f"Этап {stage}: завершён за {elapsed} с")
            self.run.status = MigrationRun.Status.DONE
        except Exception as exc:
            self.flush_issues()
            self.run.status = MigrationRun.Status.FAILED
            self.log(f"Ошибка: {exc}")
            self.run.finished_at = timezone.now()
            self.run.save(update_fields=["status", "finished_at", "stats", "timings", "stages_done"])
            raise
        self.run.finished_at = timezone.now()
        self.run.save(update_fields=["status", "finished_at", "stats", "timings", "stages_done", "verify"])
        return self.run

    # extract: проверка структуры; из Oracle — выгрузка таблиц в CSV рабочего каталога
    def do_extract(self):
        source = self.source
        missing = []
        for e in self.entities():
            if not source.has_table(e["table"]):
                missing.append(e["table"])
                continue
            columns = {c.upper() for c in source.columns(e["table"])}
            needed = {e["key"].upper()} | {s["column"].upper() for s in e["fields"].values()}
            lost = sorted(needed - columns)
            if lost:
                missing.append(f"{e['table']}: нет столбцов {', '.join(lost)}")
        if missing:
            raise MigrationError("Структура источника не соответствует маппингу: " + "; ".join(missing))
        if self.run.source_kind == MigrationRun.SourceKind.ORACLE:
            self.workdir.mkdir(parents=True, exist_ok=True)
            for e in self.entities():
                path = self.workdir / f"{e['table']}.csv"
                with path.open("w", encoding="utf-8", newline="") as fh:
                    writer = csv.writer(fh, delimiter=";")
                    writer.writerow(source.columns(e["table"]))
                    count = 0
                    for row in source.rows(e["table"]):
                        writer.writerow(row)
                        count += 1
                self.log(f"Выгружено {e['table']}: {count} строк")

    # stage: таблицы источника как есть, все столбцы — текст
    def do_stage(self):
        source = self.stage_source()
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
            for e in self.entities():
                columns = [c.strip().lower() for c in source.columns(e["table"])]
                if len(set(columns)) != len(columns) or not all(re.match(r"^[a-z0-9_$#]+$", c) for c in columns):
                    raise MigrationError(f"{e['table']}: недопустимые или повторяющиеся имена столбцов")
                table = self.stage_table(e)
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
                cols_sql = ", ".join(f'"{c}" text' for c in columns)
                cursor.execute(f"CREATE TABLE {table} (_line bigint PRIMARY KEY, {cols_sql})")
                width = len(columns)
                count = 0
                names = ", ".join(['"_line"', *(f'"{c}"' for c in columns)])
                with cursor.cursor.copy(f"COPY {table} ({names}) FROM STDIN") as copy:
                    for count, row in enumerate(source.rows(e["table"]), start=1):
                        if len(row) != width:
                            if len(row) > width:
                                self.issue("stage", e["entity"], "", f"Строка {count + 1}: лишние столбцы отброшены",
                                           MigrationIssue.Level.WARNING)
                            row = (list(row) + [""] * width)[:width]
                        copy.write_row([count, *row])
                self.run.stats.setdefault(e["entity"], {})["source"] = count
                self.log(f"Staging {e['table']}: {count} строк")

    def stage_rows(self, e: dict):
        table = self.stage_table(e)
        last = 0
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {table} WHERE false")
            names = [d[0] for d in cursor.description]
            while True:
                cursor.execute(f"SELECT * FROM {table} WHERE _line > %s ORDER BY _line LIMIT %s", [last, BATCH * 5])
                rows = cursor.fetchall()
                if not rows:
                    return
                for row in rows:
                    yield dict(zip(names, row, strict=True))
                last = rows[-1][0]

    # transform: маппинг, справочники, проверки; результат — в таблицу t<sid>_<сущность>
    def do_transform(self):
        with connection.cursor() as cursor:
            for e in self.entities():
                name = e["entity"]
                table = self.result_table(name)
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
                cursor.execute(f"CREATE TABLE {table} (legacy_id text PRIMARY KEY, data jsonb, row_hash text, ok boolean)")
                key = e["key"].lower()
                seen = set()
                bucket = self.run.stats.setdefault(name, {})
                bucket.update(transformed=0, rejected=0, warnings=0)
                out = []

                def flush(table=table, out=out):
                    # COPY занимает соединение целиком, поэтому пишем между чтениями staging
                    if out:
                        with cursor.cursor.copy(f"COPY {table} (legacy_id, data, row_hash, ok) FROM STDIN") as copy:
                            for item in out:
                                copy.write_row(item)
                        out.clear()
                    self.flush_issues()

                for raw in self.stage_rows(e):
                    legacy = (raw.get(key) or "").strip()
                    if not legacy:
                        self.issue("transform", name, "", f"Строка {raw['_line'] + 1}: пустой ключ {e['key']}")
                        bucket["rejected"] += 1
                        continue
                    if legacy in seen:
                        self.issue("transform", name, legacy, "Повторяющийся ключ — строка пропущена")
                        bucket["rejected"] += 1
                        continue
                    seen.add(legacy)
                    data, errors = {}, []
                    for target, spec in e["fields"].items():
                        try:
                            data[target] = convert(raw.get(spec["column"].lower()), spec, self.dictionaries)
                        except ValueError as exc:
                            errors.append(f"{spec['column']}: {exc}")
                    for field in e.get("required", []):
                        if data.get(field) in (None, ""):
                            errors.append(f"не заполнено обязательное поле {e['fields'][field]['column']}")
                    more_errors, warnings = _check(name, data)
                    errors += more_errors
                    for w in warnings:
                        self.issue("transform", name, legacy, w, MigrationIssue.Level.WARNING)
                    bucket["warnings"] += len(warnings)
                    for err in errors:
                        self.issue("transform", name, legacy, err)
                    ok = not errors
                    bucket["transformed" if ok else "rejected"] += 1
                    out.append([legacy, json.dumps(data, ensure_ascii=False), row_hash(data), ok])
                    if len(out) >= BATCH:
                        flush()
                flush()
                self.log(f"Transform {name}: принято {bucket['transformed']}, отклонено {bucket['rejected']}")

    def result_rows(self, name: str, *, only_ok=True):
        table = self.result_table(name)
        last = ""
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s)", [table.replace('"', "")])
            if cursor.fetchone()[0] is None:
                return
            while True:
                cursor.execute(
                    f"SELECT legacy_id, data, row_hash FROM {table} WHERE legacy_id > %s {'AND ok' if only_ok else ''} "
                    "ORDER BY legacy_id LIMIT %s", [last, BATCH],
                )
                rows = cursor.fetchall()
                if not rows:
                    return
                yield [(lid, data if isinstance(data, dict) else json.loads(data), h) for lid, data, h in rows]
                last = rows[-1][0]

    # load
    def map_for(self, entity: str) -> dict[str, tuple[int, str]]:
        if entity not in self.maps:
            self.maps[entity] = {
                lid: (tid, h) for lid, tid, h in LegacyIdMap.objects.filter(subsystem=self.subsystem, entity=entity)
                .values_list("legacy_id", "target_id", "row_hash").iterator(chunk_size=20000)
            }
        return self.maps[entity]

    def ref(self, entity: str, legacy_id) -> int | None:
        if legacy_id in (None, ""):
            return None
        hit = self.map_for(entity).get(str(legacy_id))
        return hit[0] if hit else None

    def remember(self, entity: str, pairs: list[tuple[str, int, str]]) -> None:
        current = self.map_for(entity)
        new, changed = [], []
        for legacy, target, digest in pairs:
            if legacy in current:
                changed.append((legacy, target, digest))
            else:
                new.append(LegacyIdMap(subsystem=self.subsystem, entity=entity, legacy_id=legacy, target_id=target,
                                       row_hash=digest, run=self.run))
            current[legacy] = (target, digest)
        if new:
            LegacyIdMap.objects.bulk_create(new, batch_size=BATCH)
        if changed:
            existing = {m.legacy_id: m for m in LegacyIdMap.objects.filter(
                subsystem=self.subsystem, entity=entity, legacy_id__in=[c[0] for c in changed])}
            for legacy, target, digest in changed:
                m = existing[legacy]
                m.target_id, m.row_hash, m.run = target, digest, self.run
            LegacyIdMap.objects.bulk_update(list(existing.values()), ["target_id", "row_hash", "run"], batch_size=BATCH)

    def split(self, entity: str, rows):
        """Новые, изменённые (с id записи) и число неизменённых строк пакета."""
        current = self.map_for(entity)
        new, changed, same = [], [], 0
        for legacy, data, digest in rows:
            hit = current.get(legacy)
            if hit is None:
                new.append((legacy, data, digest))
            elif hit[1] != digest:
                changed.append((legacy, data, digest, hit[0]))
            else:
                same += 1
        self.stat(entity, "unchanged", same)
        return new, changed

    def do_load(self):
        self.touched_objects: set[int] = set()
        names = [e["entity"] for e in self.entities()]
        for name in ENTITY_ORDER:
            if name in names or (name == "version" and "object" in names):
                for key in ("created", "updated", "unchanged", "load_errors"):
                    self.run.stats.setdefault(name, {})[key] = 0
                getattr(self, f"load_{name}")()
                if name != "version":
                    self.handle_missing(name)
                self.flush_issues()
                b = self.run.stats.get(name, {})
                self.log(f"Load {name}: создано {b.get('created', 0)}, обновлено {b.get('updated', 0)}, "
                         f"без изменений {b.get('unchanged', 0)}, ошибок {b.get('load_errors', 0)}")
        self.analyze()

    def analyze(self):
        """После массовой загрузки статистика планировщика устаревает — без ANALYZE сверка идёт на порядок дольше."""
        from delayu.models_business import DocumentFile
        from delayu.models_property_payments import Payment, PaymentAllocation

        models_ = (LegacyIdMap, PropertySubject, PropertyObject, PropertyVersion, PropertyRight, PropertyValue,
                   LeaseContract, LeaseContractObject, FinancialObligation, PropertyAccrual, Payment, PaymentAllocation,
                   PropertyAttachment, DocumentFile)
        with connection.cursor() as cursor:
            for model in models_:
                cursor.execute(f'ANALYZE "{model._meta.db_table}"')

    def accepted_ids(self, name: str) -> set[str]:
        table = self.result_table(name)
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s)", [table.replace('"', "")])
            if cursor.fetchone()[0] is None:
                return set()
            cursor.execute(f"SELECT legacy_id FROM {table} WHERE ok")
            return {r[0] for r in cursor.fetchall()}

    def handle_missing(self, name: str) -> None:
        """Записи прежних прогонов, которых нет среди принятых строк источника.

        Сальдо — снимок на дату перехода, поэтому исчезнувшее сальдо снимается; остальные записи остаются в системе
        (на них могут ссылаться документы, введённые после пробного переноса), в протокол выдаётся предупреждение.
        """
        missing = sorted(set(self.map_for(name)) - self.accepted_ids(name))
        self.stat(name, "missing", len(missing))
        if not missing:
            return
        if name == "balance":
            for lid in missing:
                self.drop_balance(lid)
                self.map_for("balance").pop(lid, None)
            LegacyIdMap.objects.filter(subsystem=self.subsystem, entity="balance", legacy_id__in=missing).delete()
            self.issue("load", name, "", f"Снято сальдо, отсутствующее в источнике: {len(missing)} строк",
                       MigrationIssue.Level.WARNING)
            return
        for lid in missing[:200]:
            self.issue("load", name, lid, "Запись прежнего прогона отсутствует в источнике — оставлена без изменений",
                       MigrationIssue.Level.WARNING)
        if len(missing) > 200:
            self.issue("load", name, "", f"Ещё {len(missing) - 200} записей прежних прогонов отсутствуют в источнике",
                       MigrationIssue.Level.WARNING)

    def drop_balance(self, lid: str) -> None:
        from delayu.models_property_payments import Payment

        for part in ("debt", "penalty"):
            old = self.map_for(f"balance.{part}").pop(lid, None)
            if old:
                PropertyAccrual.objects.filter(pk=old[0]).delete()
        old = self.map_for("balance.advance").pop(lid, None)
        if old:
            Payment.objects.filter(pk=old[0]).delete()
        LegacyIdMap.objects.filter(subsystem=self.subsystem, legacy_id=lid,
                                   entity__in=["balance.debt", "balance.penalty", "balance.advance"]).delete()

    def load_error(self, entity, legacy, message):
        self.issue("load", entity, legacy, message)
        self.stat(entity, "load_errors")

    # субъекты
    SUBJECT_FIELDS = ("kind", "name", "short_name", "inn", "kpp", "ogrn", "legal_address", "postal_address", "phone",
                      "is_balance_holder")

    def _subject_values(self, data):
        values = {f: data.get(f) for f in self.SUBJECT_FIELDS if f in data}
        for f, v in list(values.items()):
            if v is None:
                values[f] = False if f == "is_balance_holder" else ""
        return values

    def load_subject(self):
        for rows in self.result_rows("subject"):
            new, changed = self.split("subject", rows)
            with transaction.atomic():
                created = PropertySubject.objects.bulk_create(
                    [PropertySubject(subsystem=self.subsystem, legacy_id=lid, **self._subject_values(d)) for lid, d, _ in new],
                    batch_size=BATCH,
                )
                self.remember("subject", [(lid, obj.pk, h) for (lid, _, h), obj in zip(new, created, strict=True)])
                if changed:
                    objs = PropertySubject.objects.in_bulk([c[3] for c in changed])
                    fields = set()
                    for _lid, d, _h, pk in changed:
                        values = self._subject_values(d)
                        fields |= set(values)
                        for f, v in values.items():
                            setattr(objs[pk], f, v)
                    PropertySubject.objects.bulk_update(list(objs.values()), sorted(fields), batch_size=BATCH)
                    self.remember("subject", [(c[0], c[3], c[2]) for c in changed])
            self.stat("subject", "created", len(new))
            self.stat("subject", "updated", len(changed))

    # объекты
    OBJECT_FIELDS = ("name", "address", "cadastral_number", "oktmo", "okof", "purpose", "area", "length_m", "in_treasury")

    def _object_values(self, data):
        kind = data["kind"]
        codes = {a.code for a in kind_attrs(kind)}
        attrs = {k[6:]: v for k, v in data.items() if k.startswith("attrs.") and v not in (None, "") and k[6:] in codes}
        values = {f: data.get(f) for f in self.OBJECT_FIELDS}
        for f in ("area", "length_m"):
            values[f] = _dec(values[f])
        for f in ("name", "address", "cadastral_number", "oktmo", "okof", "purpose"):
            values[f] = values[f] or ""
        values["in_treasury"] = bool(values["in_treasury"])
        excluded = _day(data.get("excluded_at"))
        values.update(
            kind=kind, subsection=KIND_SUBSECTION[kind], attrs=attrs, included_at=_day(data["included_at"]),
            excluded_at=excluded, status=PropertyObject.Status.EXCLUDED if excluded else PropertyObject.Status.ACTIVE,
            holder_id=self.ref("subject", data.get("holder")),
        )
        return values

    def _reg_numbers(self, rows) -> dict[str, str]:
        """Реестровый номер из SAUMI; без номера — следующий по подразделу."""
        from delayu.models_property import PropertyCounter

        result, need = {}, Counter()
        for lid, d, *_ in rows:
            if d.get("reg_number"):
                result[lid] = d["reg_number"]
            else:
                need[KIND_SUBSECTION[d["kind"]]] += 1
        for subsection, count in need.items():
            counter, _ = PropertyCounter.objects.select_for_update().get_or_create(subsystem=self.subsystem,
                                                                                   key=f"reg:{subsection}")
            start = counter.value
            counter.value += count
            counter.save(update_fields=["value"])
            numbers = iter(range(start + 1, start + count + 1))
            for lid, d, *_ in rows:
                if not d.get("reg_number") and KIND_SUBSECTION[d["kind"]] == subsection:
                    result[lid] = f"{subsection}-{next(numbers):06d}"
        return result

    def load_object(self):
        taken = dict(PropertyObject.objects.filter(subsystem=self.subsystem).values_list("reg_number", "legacy_id"))
        parents = []
        for rows in self.result_rows("object"):
            new, changed = self.split("object", rows)
            with transaction.atomic():
                numbers = self._reg_numbers(new)
                objs, keep = [], []
                for lid, d, h in new:
                    number = numbers[lid]
                    if number in taken and taken[number] != lid:
                        self.load_error("object", lid, f"Реестровый номер {number} уже занят другим объектом")
                        continue
                    taken[number] = lid
                    objs.append(PropertyObject(subsystem=self.subsystem, reg_number=number, legacy_id=lid,
                                               created_by=self.user, **self._object_values(d)))
                    keep.append((lid, d, h))
                created = PropertyObject.objects.bulk_create(objs, batch_size=BATCH)
                self.remember("object", [(lid, o.pk, h) for (lid, _, h), o in zip(keep, created, strict=True)])
                self.touched_objects.update(o.pk for o in created)
                parents += [(o.pk, d.get("parent")) for (_, d, _), o in zip(keep, created, strict=True) if d.get("parent")]
                if changed:
                    existing = PropertyObject.objects.in_bulk([c[3] for c in changed])
                    fields = set()
                    for lid, d, _h, pk in changed:
                        values = self._object_values(d)
                        if d.get("reg_number") and d["reg_number"] != existing[pk].reg_number:
                            if taken.get(d["reg_number"], lid) != lid:
                                self.load_error("object", lid, f"Реестровый номер {d['reg_number']} уже занят")
                            else:
                                values["reg_number"] = d["reg_number"]
                                taken[d["reg_number"]] = lid
                        fields |= set(values)
                        for f, v in values.items():
                            setattr(existing[pk], f, v)
                        parents.append((pk, d.get("parent")))
                    PropertyObject.objects.bulk_update(list(existing.values()), sorted(fields), batch_size=BATCH)
                    self.remember("object", [(c[0], c[3], c[2]) for c in changed])
                    self.touched_objects.update(existing)
            self.stat("object", "created", len(keep))
            self.stat("object", "updated", len(changed))
        updates = []
        for pk, parent in parents:
            parent_id = self.ref("object", parent)
            if parent and parent_id is None:
                self.issue("load", "object", parent, "Родительский объект не найден", MigrationIssue.Level.WARNING)
            updates.append(PropertyObject(pk=pk, parent_id=parent_id))
        if updates:
            PropertyObject.objects.bulk_update(updates, ["parent_id"], batch_size=BATCH)
        self._sync_counters()

    def _sync_counters(self):
        from delayu.models_property import PropertyCounter

        pattern = re.compile(r"^(\d\.\d)-(\d+)$")
        top = defaultdict(int)
        for number in PropertyObject.objects.filter(subsystem=self.subsystem).values_list("reg_number", flat=True).iterator():
            m = pattern.match(number)
            if m:
                top[m.group(1)] = max(top[m.group(1)], int(m.group(2)))
        for subsection, value in top.items():
            counter, _ = PropertyCounter.objects.get_or_create(subsystem=self.subsystem, key=f"reg:{subsection}")
            if counter.value < value:
                counter.value = value
                counter.save(update_fields=["value"])

    # история: цепочка версий собирается заново для изменённых объектов
    def load_version(self):
        history = defaultdict(list)
        hashes = defaultdict(list)
        for rows in self.result_rows("version"):
            for lid, d, h in rows:
                history[d["object"]].append(d)
                hashes[d["object"]].append(h)
        changed_at = {}
        for rows in self.result_rows("object"):
            for lid, d, _ in rows:
                if d.get("changed_at"):
                    changed_at[lid] = _day(d["changed_at"])
        objects_map = self.map_for("object")
        history_map = self.map_for("history")
        touched = set(self.touched_objects)
        pending = []
        for obj_legacy, (pk, _) in objects_map.items():
            digest = row_hash([sorted(hashes.get(obj_legacy, [])), str(changed_at.get(obj_legacy))])
            if history_map.get(obj_legacy, (None, None))[1] != digest:
                touched.add(pk)
            pending.append((obj_legacy, pk, digest))
        by_pk = {pk: legacy for legacy, pk, _ in pending}
        touched = sorted(touched)
        self.stat("version", "unchanged", len(set(by_pk) - set(touched)))
        for start in range(0, len(touched), BATCH):
            chunk = touched[start:start + BATCH]
            with transaction.atomic():
                PropertyVersion.objects.filter(object_id__in=chunk).delete()
                versions = []
                for obj in PropertyObject.objects.filter(pk__in=chunk):
                    legacy = by_pk.get(obj.pk, obj.legacy_id)
                    versions += self._chain(obj, history.get(legacy, []), changed_at.get(legacy))
                PropertyVersion.objects.bulk_create(versions, batch_size=BATCH)
                self.stat("version", "created", len(versions))
        self.remember("history", [(legacy, pk, digest) for legacy, pk, digest in pending
                                  if self.maps["history"].get(legacy, (None, None))[1] != digest])

    def _chain(self, obj: PropertyObject, rows: list[dict], changed_at: date | None) -> list[PropertyVersion]:
        """Строки истории — прежние состояния с даты; текущее состояние — с даты последнего изменения."""
        from delayu.services.property_history import snapshot

        current = snapshot(obj)
        start = obj.included_at
        current_from = obj.included_at
        points = []
        for r in rows:
            day = _day(r["valid_from"])
            if day < start:
                self.issue("load", "version", obj.legacy_id,
                           f"Версия с {day:%d.%m.%Y} раньше включения в реестр — отнесена на {start:%d.%m.%Y}",
                           MigrationIssue.Level.WARNING)
                day = start
            fields = {k: r[k] for k in ("name", "address", "cadastral_number", "purpose") if r.get(k) not in (None, "")}
            if r.get("area") not in (None, ""):
                fields["area"] = format(Decimal(r["area"]).normalize(), "f")
            points.append((day, 0, fields, r.get("note") or ""))
            current_from = max(current_from, day)
        if rows and (changed_at is None or changed_at <= current_from):
            self.issue("load", "version", obj.legacy_id,
                       "Нет даты последнего изменения позже истории — текущее состояние отнесено на дату последней версии",
                       MigrationIssue.Level.WARNING)
        points.append((max(current_from, changed_at or current_from), 1, {}, ""))
        points.sort(key=lambda p: (p[0], p[1]))
        merged: dict[date, tuple[dict, str]] = {}
        for day, is_current, fields, note in points:
            data = dict(current) if is_current else {**current, **fields}
            merged[day] = (data, note or merged.get(day, ({}, ""))[1])
        days = sorted(merged)
        if days[0] > start:
            merged[start] = merged.pop(days[0])
            days = sorted(merged)
        versions, previous = [], None
        for i, day in enumerate(days):
            data, note = merged[day]
            changed = sorted(k for k in data if previous is not None and previous.get(k) != data.get(k))
            if previous is not None and not changed:
                versions[-1].valid_to = days[i + 1] if i + 1 < len(days) else None
                continue
            versions.append(PropertyVersion(object_id=obj.pk, valid_from=day, data=data, changed_fields=changed,
                                            note=note or NOTE, author=self.user))
            if len(versions) > 1:
                versions[-2].valid_to = day
            previous = data
        return versions

    # права и стоимость
    def _load_simple(self, entity, model, build):
        for rows in self.result_rows(entity):
            new, changed = self.split(entity, rows)
            with transaction.atomic():
                objs, keep = [], []
                for lid, d, h in new:
                    values = build(lid, d)
                    if values is not None:
                        objs.append(model(**values))
                        keep.append((lid, h))
                created = model.objects.bulk_create(objs, batch_size=BATCH)
                self.remember(entity, [(lid, o.pk, h) for (lid, h), o in zip(keep, created, strict=True)])
                upd, upd_keep, fields = [], [], set()
                for lid, d, h, pk in changed:
                    values = build(lid, d)
                    if values is None:
                        continue
                    fields |= set(values)
                    upd.append(model(pk=pk, **values))
                    upd_keep.append((lid, pk, h))
                if upd:
                    model.objects.bulk_update(upd, sorted(fields), batch_size=BATCH)
                    self.remember(entity, upd_keep)
            self.stat(entity, "created", len(keep))
            self.stat(entity, "updated", len(upd_keep))

    def _need(self, entity, lid, ref_entity, ref_value, label):
        target = self.ref(ref_entity, ref_value)
        if target is None:
            self.load_error(entity, lid, f"{label} с ключом {ref_value} не загружен")
        return target

    def load_right(self):
        def build(lid, d):
            obj = self._need("right", lid, "object", d["object"], "Объект")
            holder = self._need("right", lid, "subject", d["holder"], "Правообладатель")
            if obj is None or holder is None:
                return None
            return {"object_id": obj, "holder_id": holder, "kind": d["kind"], "share": d.get("share") or "",
                    "egrn_number": d.get("egrn_number") or "", "egrn_date": _day(d.get("egrn_date")),
                    "date_from": _day(d["date_from"]), "date_to": _day(d.get("date_to"))}
        self._load_simple("right", PropertyRight, build)

    def load_value(self):
        def build(lid, d):
            obj = self._need("value", lid, "object", d["object"], "Объект")
            if obj is None:
                return None
            return {"object_id": obj, "kind": d["kind"], "amount": _dec(d["amount"]),
                    "depreciation": _dec(d.get("depreciation")), "date": _day(d["date"])}
        self._load_simple("value", PropertyValue, build)

    # договоры: договор, обязательство и условия платы; начислено — по день перед датой перехода
    def load_contract(self):
        lessor_default = (PropertySubject.objects.filter(subsystem=self.subsystem, kind=PropertySubject.Kind.PUBLIC)
                          .values_list("pk", flat=True).first())
        rule = PenaltyRule.objects.filter(subsystem=self.subsystem, code=self.mapping.get("penalty_rule", "key_rate_300")).first()
        numbers = dict(LeaseContract.objects.filter(subsystem=self.subsystem).values_list("number", "legacy_id"))
        cutoff = self.run.transition_date - timedelta(days=1)
        obligation_kind = self.dictionaries.get("obligation_kind", {})
        for rows in self.result_rows("contract"):
            new, changed = self.split("contract", rows)
            for lid, d, h, *rest in [*new, *changed]:
                pk = rest[0] if rest else None
                tenant = self._need("contract", lid, "subject", d["tenant"], "Арендатор")
                lessor = self.ref("subject", d.get("lessor")) or lessor_default
                if tenant is None:
                    continue
                if numbers.get(d["number"], lid) != lid:
                    self.load_error("contract", lid, f"Номер договора {d['number']} уже есть у другого договора")
                    continue
                numbers[d["number"]] = lid
                values = {
                    "number": d["number"], "signed_at": _day(d["signed_at"]), "kind": d["kind"], "status": d["status"],
                    "lessor_id": lessor, "tenant_id": tenant, "date_from": _day(d["date_from"]),
                    "date_to": _day(d.get("date_to")), "terminated_at": _day(d.get("terminated_at")),
                    "purpose": d.get("purpose") or "", "egrn_number": d.get("egrn_number") or "",
                }
                with transaction.atomic():
                    if pk is None:
                        contract = LeaseContract.objects.create(subsystem=self.subsystem, legacy_id=lid,
                                                                created_by=self.user, **values)
                        self.stat("contract", "created")
                    else:
                        LeaseContract.objects.filter(pk=pk).update(**values)
                        contract = LeaseContract.objects.get(pk=pk)
                        self.stat("contract", "updated")
                    self._obligation(contract, d, rule, cutoff, obligation_kind)
                    self.remember("contract", [(lid, contract.pk, h)])

    def _obligation(self, contract, d, rule, cutoff, obligation_kind):
        if contract.kind == LeaseContract.Kind.FREE_USE:
            return
        end = contract.terminated_at or contract.date_to
        ob = contract.obligations.order_by("pk").first()
        values = {
            "kind": obligation_kind.get(contract.kind, FinancialObligation.Kind.RENT),
            "periodicity": d.get("periodicity") or FinancialObligation.Periodicity.MONTH,
            "due_day": d.get("due_day") or 10, "kbk": d.get("kbk") or "", "oktmo": d.get("oktmo") or "",
            "date_from": contract.date_from, "date_to": end,
            "accrued_to": min(cutoff, end) if end else cutoff,
        }
        if ob is None:
            ob = FinancialObligation.objects.create(contract=contract, penalty_rule=rule, **values)
        else:
            FinancialObligation.objects.filter(pk=ob.pk).update(**values)
        if d.get("annual_amount") not in (None, "") and contract.kind != LeaseContract.Kind.SALE_INSTALLMENT:
            ObligationTerms.objects.update_or_create(
                obligation=ob, valid_from=contract.date_from,
                defaults={"params": {"annual_amount": d["annual_amount"]}, "note": NOTE, "author": self.user},
            )
        elif contract.kind == LeaseContract.Kind.SALE_INSTALLMENT:
            self.issue("load", "contract", contract.legacy_id, "График рассрочки переносится отдельно — сформируйте в карточке",
                       MigrationIssue.Level.WARNING)

    def load_contract_object(self):
        def build(lid, d):
            contract = self._need("contract_object", lid, "contract", d["contract"], "Договор")
            obj = self._need("contract_object", lid, "object", d["object"], "Объект")
            if contract is None or obj is None:
                return None
            return {"contract_id": contract, "object_id": obj, "area": _dec(d.get("area"))}
        self._load_simple("contract_object", LeaseContractObject, build)

    # сальдо на дату перехода: долг и пени — начислениями «входящее сальдо», переплата — авансом
    def load_balance(self):
        from delayu.services import property_payments as pay

        day = self.run.transition_date - timedelta(days=1)
        for rows in self.result_rows("balance"):
            new, changed = self.split("balance", rows)
            for lid, d, h, *rest in [*new, *changed]:
                contract_id = self._need("balance", lid, "contract", d["contract"], "Договор")
                if contract_id is None:
                    continue
                contract = LeaseContract.objects.select_related("tenant").get(pk=contract_id)
                ob = contract.obligations.order_by("pk").first()
                if ob is None:
                    self.load_error("balance", lid, f"У договора {contract.number} нет обязательства для сальдо")
                    continue
                if d.get("kbk") and ob.kbk and d["kbk"] != ob.kbk:
                    self.issue("load", "balance", lid, f"КБК сальдо {d['kbk']} отличается от КБК договора {ob.kbk}",
                               MigrationIssue.Level.WARNING)
                debt, penalty = _dec(d.get("debt")) or Decimal(0), _dec(d.get("penalty")) or Decimal(0)
                with transaction.atomic():
                    self.drop_balance(lid)
                    reason = f"Входящее сальдо на {self.run.transition_date:%d.%m.%Y} (перенос из SAUMI)"
                    if debt > 0:
                        a = PropertyAccrual.objects.create(
                            obligation=ob, contract=contract, kind=PropertyAccrual.Kind.OPENING, period_from=day,
                            period_to=day, due_date=day, posted_on=day, amount=debt, reason=reason, author=self.user)
                        self.remember("balance.debt", [(lid, a.pk, h)])
                    if penalty:
                        a = PropertyAccrual.objects.create(
                            obligation=ob, contract=contract, kind=PropertyAccrual.Kind.OPENING_PENALTY, period_from=day,
                            period_to=day, due_date=day, posted_on=day, amount=penalty, reason=reason, author=self.user)
                        self.remember("balance.penalty", [(lid, a.pk, h)])
                    if debt < 0:
                        payment, _ = pay.create_payment(self.subsystem, {
                            "date": day, "amount": -debt, "doc_number": f"SAUMI-{lid}"[:32],
                            "payer_name": contract.tenant.name, "payer_inn": contract.tenant.inn, "kbk": ob.kbk,
                            "purpose": f"Переплата по договору {contract.number} на дату перехода (перенос из SAUMI)",
                        }, user=self.user)
                        pay.allocate(payment, contract, user=self.user, rule="перенос из SAUMI")
                        self.remember("balance.advance", [(lid, payment.pk, h)])
                    self.remember("balance", [(lid, contract.pk, h)])
                self.stat("balance", "updated" if rest else "created")

    # файлы: копия с проверкой контрольной суммы
    def load_file(self):
        from delayu.models_business import DocumentFile

        user = self.user
        if user is None:
            raise MigrationError("Для переноса файлов укажите пользователя (--user)")
        for rows in self.result_rows("file"):
            new, changed = self.split("file", rows)
            for lid, d, h, *rest in [*new, *changed]:
                obj_id = self._need("file", lid, "object", d["object"], "Объект")
                if obj_id is None:
                    continue
                try:
                    content = self.source.file_path(d["path"]).read_bytes()
                except (OSError, SourceError) as exc:
                    self.load_error("file", lid, f"Файл {d['path']} недоступен: {exc}")
                    continue
                digest = hashlib.sha256(content).hexdigest()
                if d.get("sha256") and d["sha256"].lower() != digest:
                    self.load_error("file", lid, f"Контрольная сумма файла {d['path']} не совпадает")
                    continue
                with transaction.atomic():
                    if rest:
                        old = PropertyAttachment.objects.filter(pk=rest[0]).select_related("document").first()
                        if old:
                            document = old.document
                            old.delete()
                            document.delete()
                    document = DocumentFile(subsystem=self.subsystem, title=d.get("title") or Path(d["path"]).name,
                                            doc_type=DocumentFile.DocType.SCAN, content_sha256=digest, uploaded_by=user,
                                            description=NOTE)
                    document.file.save(Path(d["path"]).name, ContentFile(content), save=False)
                    document.save()
                    att = PropertyAttachment.objects.create(object_id=obj_id, kind=d.get("kind") or "scan", document=document)
                    self.remember("file", [(lid, att.pk, h)])
                self.stat("file", "updated" if rest else "created")

    # verify: сверка источника и результата
    def do_verify(self):
        self.run.verify = reconcile(self)


def _mapped(subsystem, entity: str):
    return LegacyIdMap.objects.filter(subsystem=subsystem, entity=entity).values("target_id")


def _source_rows(pipeline: Pipeline, name: str) -> list[tuple[str, dict]]:
    return [(lid, d) for rows in pipeline.result_rows(name) for lid, d, _ in rows]


def reconcile(pipeline: Pipeline) -> dict:
    from delayu.services.property_debt import contract_balance

    subsystem = pipeline.subsystem
    names = [e["entity"] for e in pipeline.entities()]
    report = {"entities": [], "sections": [], "kinds": [], "contracts": {}, "balances": [], "rows": [],
              "incomplete_subjects": [], "contracts_without_obligation": [], "contracts_without_objects": []}
    for name in names:
        s = pipeline.run.stats.get(name, {})
        if name == "version":
            objects = pipeline.map_for("object")
            loaded = sum(1 for _, d in _source_rows(pipeline, "version") if d["object"] in objects)
        else:
            loaded = len(set(pipeline.map_for(name)) & pipeline.accepted_ids(name))
        report["entities"].append({"entity": name, "source": s.get("source", 0), "accepted": s.get("transformed", 0),
                                   "rejected": s.get("rejected", 0), "loaded": loaded,
                                   "missing": s.get("missing", 0), "diff": s.get("transformed", 0) - loaded})
    if "object" in names:
        src = _source_rows(pipeline, "object")
        src_sections = Counter(KIND_SUBSECTION[d["kind"]] for _, d in src)
        src_kinds = Counter(d["kind"] for _, d in src)
        objects = PropertyObject.objects.filter(subsystem=subsystem, pk__in=_mapped(subsystem, "object"))
        dst_sections = Counter(objects.values_list("subsection", flat=True))
        dst_kinds = Counter(objects.values_list("kind", flat=True))
        for key in sorted(set(src_sections) | set(dst_sections)):
            report["sections"].append({"key": key, "source": src_sections[key], "target": dst_sections[key],
                                       "diff": dst_sections[key] - src_sections[key]})
        for key in sorted(set(src_kinds) | set(dst_kinds)):
            report["kinds"].append({"key": key, "source": src_kinds[key], "target": dst_kinds[key],
                                    "diff": dst_kinds[key] - src_kinds[key]})
        db = {o["legacy_id"]: o for o in objects.values("legacy_id", "name", "address", "cadastral_number", "area", "kind")}
        mismatches = 0
        for lid, d in src:
            o = db.get(lid)
            if o is None:
                mismatches += 1
                if len(report["rows"]) < 200:
                    report["rows"].append({"entity": "object", "legacy_id": lid, "field": "—", "source": "есть",
                                           "target": "нет"})
                continue
            for field in ("name", "address", "cadastral_number", "kind"):
                if (d.get(field) or "") != (o[field] or ""):
                    mismatches += 1
                    if len(report["rows"]) < 200:
                        report["rows"].append({"entity": "object", "legacy_id": lid, "field": field,
                                               "source": d.get(field) or "", "target": o[field] or ""})
            if _dec(d.get("area")) != o["area"]:
                mismatches += 1
                if len(report["rows"]) < 200:
                    report["rows"].append({"entity": "object", "legacy_id": lid, "field": "area",
                                           "source": d.get("area") or "", "target": str(o["area"] or "")})
        report["row_mismatches"] = mismatches
    if "subject" in names:
        subjects = PropertySubject.objects.filter(subsystem=subsystem, pk__in=_mapped(subsystem, "subject"))
        incomplete = subjects.filter(kind__in=[PropertySubject.Kind.LEGAL, PropertySubject.Kind.ENTREPRENEUR]).filter(
            inn="") | subjects.filter(legal_address="", postal_address="")
        report["incomplete_subjects"] = [{"legacy_id": s.legacy_id, "name": s.name, "inn": s.inn}
                                         for s in incomplete.distinct().order_by("name")[:500]]
        report["incomplete_subjects_count"] = incomplete.distinct().count()
    if "contract" in names:
        src = _source_rows(pipeline, "contract")
        contracts = LeaseContract.objects.filter(subsystem=subsystem, pk__in=_mapped(subsystem, "contract"))
        report["contracts"] = {
            "source_active": sum(1 for _, d in src if d["status"] == "active"),
            "target_active": contracts.filter(status=LeaseContract.Status.ACTIVE).count(),
            "source_total": len(src), "target_total": contracts.count(),
        }
        report["contracts_without_obligation"] = list(
            contracts.exclude(kind=LeaseContract.Kind.FREE_USE).filter(obligations__isnull=True).values_list("number", flat=True)[:500])
        report["contracts_without_objects"] = list(contracts.filter(items__isnull=True).values_list("number", flat=True)[:500])
    if "balance" in names:
        day = pipeline.run.transition_date - timedelta(days=1)
        expected = defaultdict(lambda: [Decimal(0), Decimal(0)])
        for _, d in _source_rows(pipeline, "balance"):
            expected[d["contract"]][0] += _dec(d.get("debt")) or 0
            expected[d["contract"]][1] += _dec(d.get("penalty")) or 0
        contracts = {c.legacy_id: c for c in LeaseContract.objects.filter(subsystem=subsystem, legacy_id__in=list(expected))}
        diffs = 0
        total = [Decimal(0), Decimal(0), Decimal(0), Decimal(0)]
        for legacy, (debt, pen) in sorted(expected.items()):
            c = contracts.get(legacy)
            b = contract_balance(c, day) if c else {"debt": Decimal(0), "penalty_debt": Decimal(0)}
            total[0] += debt
            total[1] += pen
            total[2] += b["debt"]
            total[3] += b["penalty_debt"]
            if b["debt"] != debt or b["penalty_debt"] != pen:
                diffs += 1
                if len(report["balances"]) < 500:
                    report["balances"].append({"contract": c.number if c else legacy, "source_debt": str(debt),
                                               "target_debt": str(b["debt"]), "source_penalty": str(pen),
                                               "target_penalty": str(b["penalty_debt"])})
        report["balance_diffs"] = diffs
        report["balance_totals"] = {"source_debt": str(total[0]), "source_penalty": str(total[1]),
                                    "target_debt": str(total[2]), "target_penalty": str(total[3])}
    report["issues"] = dict(Counter(pipeline.run.issues.values_list("level", flat=True)))
    report["ok"] = (
        all(e["diff"] == 0 for e in report["entities"])
        and all(r["diff"] == 0 for r in report["sections"])
        and report.get("row_mismatches", 0) == 0
        and report.get("balance_diffs", 0) == 0
        and report["contracts"].get("source_active", 0) == report["contracts"].get("target_active", 0)
    )
    return report


# --- запуск ---------------------------------------------------------------------------------

def start_run(subsystem, *, source: str, transition_date: date, user=None) -> MigrationRun:
    kind = source.partition(":")[0]
    if kind not in MigrationRun.SourceKind.values:
        raise MigrationError("Источник задаётся как csv:<каталог> или oracle:<user>/<password>@<dsn>")
    with transaction.atomic():
        last = MigrationRun.objects.select_for_update().filter(subsystem=subsystem).order_by("-number").first()
        busy = MigrationRun.objects.filter(subsystem=subsystem, status=MigrationRun.Status.RUNNING).first()
        if busy:
            raise MigrationError(f"Прогон № {busy.number} не завершён: продолжите его (--run {busy.number}) "
                                 "или отметьте прерванным")
        stored = source if kind == "csv" else re.sub(r"/[^@]*@", "/***@", source)
        return MigrationRun.objects.create(subsystem=subsystem, number=(last.number + 1) if last else 1, source_kind=kind,
                                           source=stored, transition_date=transition_date, author=user)


def abort_run(subsystem, number: int) -> MigrationRun:
    run = MigrationRun.objects.filter(subsystem=subsystem, number=number).first()
    if run is None:
        raise MigrationError(f"Нет прогона № {number}")
    if run.status != MigrationRun.Status.RUNNING:
        raise MigrationError(f"Прогон № {number} не выполняется")
    run.status = MigrationRun.Status.FAILED
    run.finished_at = timezone.now()
    run.log += f"{timezone.localtime():%d.%m.%Y %H:%M:%S} Прогон отмечен прерванным\n"
    run.save(update_fields=["status", "finished_at", "log"])
    return run


def run_migration(subsystem, *, source: str, transition_date: date, mapping_path=None, stages=STAGES, entities=None,
                  user=None, run: MigrationRun | None = None, files_root: str = "") -> MigrationRun:
    mapping = load_mapping(mapping_path)
    if run is None:
        run = start_run(subsystem, source=source, transition_date=transition_date, user=user)
    else:
        run.status = MigrationRun.Status.RUNNING
        run.save(update_fields=["status"])
    pipeline = Pipeline(run, mapping=mapping, source_spec=source, user=user, entities=entities, files_root=files_root)
    return pipeline.execute(stages)


def verify_xlsx(run: MigrationRun) -> bytes:
    from openpyxl import Workbook

    v = run.verify or {}
    wb = Workbook()
    ws = wb.active
    ws.title = "Сводка"
    ws.append([f"Сверка переноса SAUMI → ДелаЮ, прогон № {run.number}, дата перехода {run.transition_date:%d.%m.%Y}"])
    ws.append(["Итог", "расхождений нет" if v.get("ok") else "есть расхождения"])
    ws.append([])
    ws.append(["Сущность", "Строк в источнике", "Принято", "Отклонено", "Загружено", "Разница"])
    for e in v.get("entities", []):
        ws.append([e["entity"], e["source"], e["accepted"], e["rejected"], e["loaded"], e["diff"]])
    ws.append([])
    ws.append(["Подраздел реестра", "SAUMI", "ДелаЮ", "Разница"])
    for r in v.get("sections", []):
        ws.append([r["key"], r["source"], r["target"], r["diff"]])
    c = v.get("contracts") or {}
    if c:
        ws.append([])
        ws.append(["Договоры действующие", c.get("source_active"), c.get("target_active")])
        ws.append(["Договоры всего", c.get("source_total"), c.get("target_total")])
    for title, key, header, cols in (
        ("Сальдо", "balances", ["Договор", "Долг SAUMI", "Долг ДелаЮ", "Пени SAUMI", "Пени ДелаЮ"],
         ["contract", "source_debt", "target_debt", "source_penalty", "target_penalty"]),
        ("Построчно", "rows", ["Сущность", "Ключ SAUMI", "Поле", "SAUMI", "ДелаЮ"],
         ["entity", "legacy_id", "field", "source", "target"]),
        ("Неполные реквизиты", "incomplete_subjects", ["Ключ SAUMI", "Наименование", "ИНН"], ["legacy_id", "name", "inn"]),
    ):
        sheet = wb.create_sheet(title)
        sheet.append(header)
        for row in v.get(key, []):
            sheet.append([row.get(col) for col in cols])
    sheet = wb.create_sheet("Замечания")
    sheet.append(["Этап", "Сущность", "Ключ SAUMI", "Уровень", "Текст"])
    for i in run.issues.order_by("entity", "pk")[:50000]:
        sheet.append([i.stage, i.entity, i.legacy_id, i.get_level_display(), i.message])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

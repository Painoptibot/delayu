"""Кабинет балансодержателя (P08): свои объекты, заявки, рассмотрение, применение к реестру.

Принятая заявка вносится в реестр теми же операциями, что и правка сотрудником:
изменения — через историю карточки (property_history), новый объект — включением,
выбытие — исключением. Автор версии — сотрудник, принявший заявку; номер заявки и
подавший её сотрудник балансодержателя — в комментарии версии.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from delayu.models import (
    DocumentFile,
    HolderRequest,
    Notification,
    PropertyAttachment,
    PropertyBasisDocument,
    PropertyCounter,
    PropertyDisposal,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyValue,
    RoleModulePermission,
    SubsystemMembership,
)
from delayu.services import property_history as history
from delayu.services.property_objects import exclude_object, include_object
from delayu.services.property_registry import (
    CADASTRAL_RE,
    REAL_ESTATE_KINDS,
    attr_display,
    attr_label,
    kind_attrs,
)

K = HolderRequest.Kind
S = HolderRequest.Status

MODULE = "P08"
MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_FILES = 10
OBJECT_FIELDS = ("name", "address", "cadastral_number", "oktmo", "okof", "purpose", "area", "length_m")
DECIMAL_FIELDS = frozenset({"area", "length_m"})
VALUE_KINDS = (PropertyValue.Kind.BALANCE, PropertyValue.Kind.RESIDUAL)
DISPOSAL_KINDS = (
    PropertyDisposal.Kind.WRITE_OFF,
    PropertyDisposal.Kind.TRANSFER,
    PropertyDisposal.Kind.SALE,
    PropertyDisposal.Kind.DEMOLITION,
)
RIGHT_KINDS = (PropertyRight.Kind.OPERATIVE, PropertyRight.Kind.ECONOMIC, PropertyRight.Kind.PERMANENT_USE)
BASIS_KINDS = (
    PropertyBasisDocument.Kind.ORDER,
    PropertyBasisDocument.Kind.ACT,
    PropertyBasisDocument.Kind.DECISION,
    PropertyBasisDocument.Kind.CONTRACT,
    PropertyBasisDocument.Kind.EGRN,
    PropertyBasisDocument.Kind.OTHER,
)


class HolderError(ValueError):
    pass


# --- видимость ---------------------------------------------------------------

def holder_subjects(membership):
    """Балансодержатели, от имени которых работает пользователь: по организации членства."""
    if membership is None or membership.organization_id is None:
        return PropertySubject.objects.none()
    return PropertySubject.objects.filter(
        subsystem=membership.subsystem, organization_id=membership.organization_id, is_active=True
    )


def own_objects(subsystem, subjects):
    """Объекты, где субъект — текущий правообладатель или у него действует право."""
    subject_ids = list(subjects.values_list("pk", flat=True)) if hasattr(subjects, "values_list") else list(subjects)
    if not subject_ids:
        return PropertyObject.objects.none()
    by_right = PropertyRight.objects.filter(holder_id__in=subject_ids, date_to__isnull=True).values("object_id")
    return PropertyObject.objects.filter(subsystem=subsystem).filter(Q(holder_id__in=subject_ids) | Q(pk__in=by_right))


def default_right_kind(subject: PropertySubject, object_kind: str) -> str:
    if object_kind == PropertyObject.Kind.LAND:
        return PropertyRight.Kind.PERMANENT_USE
    if subject.legal_form == PropertySubject.LegalForm.MUP:
        return PropertyRight.Kind.ECONOMIC
    return PropertyRight.Kind.OPERATIVE


def reviewers(subsystem):
    """Сотрудники департамента, рассматривающие заявки (полный доступ к P08)."""
    roles = RoleModulePermission.objects.filter(
        role__subsystem=subsystem, module__code=MODULE, can_delete=True
    ).values("role_id")
    users = {}
    for m in SubsystemMembership.objects.filter(subsystem=subsystem, role_id__in=roles, user__is_active=True).select_related("user"):
        users.setdefault(m.user_id, m.user)
    return list(users.values())


def _notify(user, req: HolderRequest, title: str, body: str = "", level: str = "info") -> None:
    if user is None:
        return
    Notification.objects.create(user=user, subsystem=req.subsystem, title=title[:255], body=body[:2000],
                                link=f"/property/cabinet/requests/{req.pk}/", level=level)


def next_number(subsystem, year: int) -> str:
    with transaction.atomic():
        counter, _ = PropertyCounter.objects.select_for_update().get_or_create(
            subsystem=subsystem, key=f"holder-request:{year}"
        )
        counter.value += 1
        counter.save(update_fields=["value"])
        return f"ЗБ-{year}-{counter.value:04d}"


# --- нормализация значений --------------------------------------------------

def _plain(value):
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _decimal(value, label: str) -> Decimal | None:
    if value in (None, ""):
        return None
    if isinstance(value, Decimal):
        result = value
    else:
        text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            result = Decimal(text)
        except InvalidOperation:
            raise HolderError(f"{label}: «{value}» — не число") from None
    if result < 0:
        raise HolderError(f"{label}: значение не может быть отрицательным")
    return result.quantize(Decimal("0.01"))


def _check_cadastral(subsystem, value: str, exclude_pk=None) -> None:
    if not value:
        return
    if not CADASTRAL_RE.match(value):
        raise HolderError("Формат кадастрового номера: 23:43:0000000:123")
    dup = PropertyObject.objects.filter(subsystem=subsystem, cadastral_number=value, status=PropertyObject.Status.ACTIVE)
    if exclude_pk:
        dup = dup.exclude(pk=exclude_pk)
    first = dup.first()
    if first:
        raise HolderError(f"Объект с кадастровым номером {value} уже в реестре: {first.reg_number}")


def _own_active(subsystem, subject: PropertySubject, obj: PropertyObject) -> PropertyObject:
    if obj is None or not own_objects(subsystem, PropertySubject.objects.filter(pk=subject.pk)).filter(pk=obj.pk).exists():
        raise HolderError("Объект не закреплён за балансодержателем")
    if obj.status != PropertyObject.Status.ACTIVE:
        raise HolderError(f"Объект {obj.reg_number} исключён из реестра")
    return obj


def _open_on(obj: PropertyObject, kinds) -> HolderRequest | None:
    return HolderRequest.objects.filter(object=obj, status=S.SUBMITTED, kind__in=kinds).first()


def latest_values(obj: PropertyObject, day: date | None = None) -> dict:
    qs = obj.values.all()
    if day:
        qs = qs.filter(date__lte=day)
    result = {}
    for value in qs.order_by("kind", "-date", "-pk"):
        result.setdefault(value.kind, value)
    return result


# --- подача -------------------------------------------------------------------

def _change_payload(obj: PropertyObject, changes: dict, effective: date) -> tuple[dict, dict]:
    allowed = set(OBJECT_FIELDS) | {history.ATTR_PREFIX + a.code for a in kind_attrs(obj.kind)}
    unknown = set(changes) - allowed
    if unknown:
        raise HolderError(f"Эти сведения балансодержатель не меняет: {', '.join(sorted(unknown))}")
    if effective < obj.included_at:
        raise HolderError(f"Дата раньше даты включения объекта в реестр ({obj.included_at:%d.%m.%Y})")
    state = history.state_on(obj, effective)
    if state is None:
        raise HolderError(f"Объект не числится в реестре на {effective:%d.%m.%Y}")
    normalized = history.normalize_changes({k: (None if v == "" else v) for k, v in changes.items()})
    delta = {k: v for k, v in normalized.items() if state.get(k) != v}
    if not delta:
        raise HolderError("Изменений нет: сведения совпадают с реестром")
    if "cadastral_number" in delta:
        _check_cadastral(obj.subsystem, delta["cadastral_number"] or "", exclude_pk=obj.pk)
    if "name" in delta and not delta["name"]:
        raise HolderError("Наименование объекта не может быть пустым")
    return delta, {k: state.get(k) for k in delta}


def _value_rows(subsystem, subject, rows: list[dict], day: date) -> list[dict]:
    if not rows:
        raise HolderError("Нет строк со стоимостью")
    result = []
    seen = set()
    for row in rows:
        obj = _own_active(subsystem, subject, row["object"])
        kind = row["kind"]
        if kind not in VALUE_KINDS:
            raise HolderError(f"{obj.reg_number}: балансодержатель сообщает балансовую или остаточную стоимость")
        if (obj.pk, kind) in seen:
            raise HolderError(f"{obj.reg_number}: стоимость «{PropertyValue.Kind(kind).label}» указана дважды")
        seen.add((obj.pk, kind))
        amount = _decimal(row.get("amount"), f"{obj.reg_number}, сумма")
        if amount is None:
            raise HolderError(f"{obj.reg_number}: не указана сумма")
        depreciation = _decimal(row.get("depreciation"), f"{obj.reg_number}, амортизация")
        current = latest_values(obj).get(kind)
        result.append({
            "object_id": obj.pk, "reg_number": obj.reg_number, "name": obj.name, "kind": kind,
            "amount": _plain(amount), "depreciation": _plain(depreciation) if depreciation is not None else None,
            "date": day.isoformat(),
            "old_amount": _plain(current.amount) if current else None,
            "old_date": current.date.isoformat() if current else None,
        })
    by_object: dict[int, dict] = {}
    for row in result:
        by_object.setdefault(row["object_id"], {})[row["kind"]] = row
    for object_id, kinds in by_object.items():
        residual = kinds.get(PropertyValue.Kind.RESIDUAL)
        if residual is None:
            continue
        balance_row = kinds.get(PropertyValue.Kind.BALANCE)
        balance = Decimal(balance_row["amount"]) if balance_row else None
        if balance is None:
            current = latest_values(PropertyObject.objects.get(pk=object_id)).get(PropertyValue.Kind.BALANCE)
            balance = current.amount if current else None
        if balance is not None and Decimal(residual["amount"]) > balance:
            raise HolderError(f"{residual['reg_number']}: остаточная стоимость больше балансовой")
    return result


def _store_files(subsystem, user, files) -> list[DocumentFile]:
    files = list(files or [])
    if len(files) > MAX_FILES:
        raise HolderError(f"Не больше {MAX_FILES} файлов к заявке")
    stored = []
    for name, content in files:
        if len(content) > MAX_FILE_SIZE:
            raise HolderError(f"Файл {name} больше 20 МБ")
        from delayu.services.property_docs import store_file

        stored.append(store_file(subsystem, user, title=name, name=name, content=content,
                                 doc_type=DocumentFile.DocType.SCAN))
    return stored


@transaction.atomic
def submit(subsystem, user, holder: PropertySubject, kind: str, *, effective: date, basis: dict,
           obj: PropertyObject | None = None, changes: dict | None = None, object_kind: str = "",
           right_kind: str = "", value_rows: list[dict] | None = None, disposal_kind: str = "",
           comment: str = "", files=None, source_file: DocumentFile | None = None) -> HolderRequest:
    if holder.subsystem_id != subsystem.pk:
        raise HolderError("Балансодержатель из другого контура")
    if not (basis.get("number") and basis.get("date")):
        raise HolderError("Укажите номер и дату документа-основания")
    if basis.get("kind") and basis["kind"] not in BASIS_KINDS:
        raise HolderError("Недопустимый вид документа-основания")
    req = HolderRequest(subsystem=subsystem, kind=kind, holder=holder, effective_date=effective, author=user,
                        comment=comment.strip(), basis_kind=basis.get("kind") or PropertyBasisDocument.Kind.ORDER,
                        basis_number=basis["number"][:128], basis_date=basis["date"],
                        basis_title=(basis.get("title") or "")[:512], source_file=source_file)
    if kind == K.CHANGE:
        _own_active(subsystem, holder, obj)
        if _open_on(obj, (K.CHANGE, K.DISPOSAL)):
            raise HolderError(f"По объекту {obj.reg_number} уже есть заявка на рассмотрении")
        req.object = obj
        req.changes, req.baseline = _change_payload(obj, changes or {}, effective)
    elif kind == K.VALUE:
        rows = _value_rows(subsystem, holder, value_rows or [], effective)
        req.changes = {"values": rows}
        if len({r["object_id"] for r in rows}) == 1:
            req.object_id = rows[0]["object_id"]
    elif kind == K.DISPOSAL:
        _own_active(subsystem, holder, obj)
        if _open_on(obj, (K.CHANGE, K.DISPOSAL)):
            raise HolderError(f"По объекту {obj.reg_number} уже есть заявка на рассмотрении")
        if disposal_kind not in DISPOSAL_KINDS:
            raise HolderError("Укажите основание выбытия")
        if effective < obj.included_at:
            raise HolderError("Дата выбытия раньше даты включения объекта в реестр")
        req.object = obj
        req.changes = {"kind": disposal_kind}
        req.baseline = {"status": obj.status}
    elif kind == K.NEW:
        if object_kind not in PropertyObject.Kind.values:
            raise HolderError("Укажите вид объекта")
        right_kind = right_kind or default_right_kind(holder, object_kind)
        if right_kind not in RIGHT_KINDS:
            raise HolderError("Недопустимый вид права")
        payload = history.normalize_changes({k: v for k, v in (changes or {}).items() if v not in (None, "")})
        allowed = set(OBJECT_FIELDS) | {history.ATTR_PREFIX + a.code for a in kind_attrs(object_kind)}
        if object_kind not in REAL_ESTATE_KINDS:
            allowed -= {"cadastral_number", "area", "length_m", "oktmo"}
        payload = {k: v for k, v in payload.items() if k in allowed}
        if not payload.get("name"):
            raise HolderError("Укажите наименование объекта")
        _check_cadastral(subsystem, payload.get("cadastral_number") or "")
        if effective > timezone.localdate():
            raise HolderError("Дата принятия к учёту не может быть в будущем")
        req.object_kind = object_kind
        req.right_kind = right_kind
        req.changes = payload
    else:
        raise HolderError("Неизвестный вид заявки")
    req.number = next_number(subsystem, timezone.localdate().year)
    req.save()
    stored = _store_files(subsystem, user, files)
    if stored:
        req.files.set(stored)
    for reviewer in reviewers(subsystem):
        _notify(reviewer, req, f"Заявка балансодержателя № {req.number}",
                f"{holder}: {req.get_kind_display().lower()}" + (f", объект {req.object.reg_number}" if req.object else ""))
    return req


# --- было / стало -------------------------------------------------------------

def _field_label(object_kind: str, key: str) -> str:
    if key.startswith(history.ATTR_PREFIX):
        return attr_label(object_kind, key[len(history.ATTR_PREFIX):])
    return str(PropertyObject._meta.get_field(key.removesuffix("_id")).verbose_name)


def _display(object_kind: str, key: str, value) -> str:
    if value in (None, ""):
        return "—"
    if key.startswith(history.ATTR_PREFIX):
        return attr_display(object_kind, key[len(history.ATTR_PREFIX):], value) or "—"
    return str(value)


def _money(value) -> str:
    if value in (None, ""):
        return "—"
    return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",")


def diff(req: HolderRequest) -> dict:
    """Строки сравнения: было (на дату подачи), стало (заявка), сейчас в реестре — если уже иначе."""
    rows = []
    if req.kind == K.CHANGE and req.object_id:
        obj = req.object
        now = history.snapshot(obj) if req.is_open else {}
        for key, new in req.changes.items():
            old = req.baseline.get(key)
            row = {"label": _field_label(obj.kind, key), "old": _display(obj.kind, key, old),
                   "new": _display(obj.kind, key, new), "current": None}
            if req.is_open and now.get(key) != old:
                row["current"] = _display(obj.kind, key, now.get(key))
            rows.append(row)
    elif req.kind == K.NEW:
        for key, new in req.changes.items():
            rows.append({"label": _field_label(req.object_kind, key), "old": "—",
                         "new": _display(req.object_kind, key, new), "current": None})
    elif req.kind == K.VALUE:
        for row in req.changes.get("values", []):
            old = _money(row.get("old_amount"))
            if row.get("old_date"):
                old += f" на {date.fromisoformat(row['old_date']):%d.%m.%Y}"
            new = f"{_money(row['amount'])} на {date.fromisoformat(row['date']):%d.%m.%Y}"
            if row.get("depreciation") is not None:
                new += f", амортизация {_money(row['depreciation'])}"
            rows.append({"label": f"{row['reg_number']} {row['name']} — {PropertyValue.Kind(row['kind']).label.lower()}",
                         "old": old, "new": new, "current": None, "object_id": row["object_id"]})
    elif req.kind == K.DISPOSAL and req.object_id:
        rows.append({"label": "Статус в реестре", "old": PropertyObject.Status.ACTIVE.label,
                     "new": f"{PropertyObject.Status.EXCLUDED.label} с {req.effective_date:%d.%m.%Y}",
                     "current": None})
        rows.append({"label": "Основание выбытия", "old": "—",
                     "new": PropertyDisposal.Kind(req.changes["kind"]).label, "current": None})
    stale = any(r["current"] is not None for r in rows)
    return {"rows": rows, "stale": stale}


# --- рассмотрение -------------------------------------------------------------

def _basis(req: HolderRequest) -> PropertyBasisDocument:
    return PropertyBasisDocument.objects.create(
        subsystem=req.subsystem, kind=req.basis_kind or PropertyBasisDocument.Kind.ORDER, number=req.basis_number,
        date=req.basis_date, issuer=req.holder.name[:255],
        title=req.basis_title or f"Заявка балансодержателя № {req.number}",
    )


def _note(req: HolderRequest) -> str:
    author = (req.author.get_full_name() or req.author.username) if req.author else "—"
    return f"Заявка балансодержателя № {req.number} ({req.holder}); подал: {author}"[:512]


def _attach_files(req: HolderRequest, obj: PropertyObject) -> None:
    for f in req.files.all():
        PropertyAttachment.objects.get_or_create(object=obj, document=f, defaults={"kind": PropertyAttachment.Kind.SCAN})


@transaction.atomic
def accept(req: HolderRequest, reviewer, comment: str = "") -> HolderRequest:
    req = HolderRequest.objects.select_for_update().get(pk=req.pk)
    if req.status != S.SUBMITTED:
        raise HolderError("Заявка уже рассмотрена или отозвана")
    basis = _basis(req)
    try:
        if req.kind == K.CHANGE:
            obj = req.object
            if obj is None or obj.status != PropertyObject.Status.ACTIVE:
                raise HolderError("Объект исключён из реестра — заявку нужно отклонить")
            if "cadastral_number" in req.changes:
                _check_cadastral(req.subsystem, req.changes["cadastral_number"] or "", exclude_pk=obj.pk)
            version = history.apply_change(obj, req.changes, req.effective_date, basis=basis, author=reviewer,
                                           note=_note(req))
            if version is None:
                raise HolderError("Сведения реестра уже совпадают с заявкой — её можно отклонить")
            _attach_files(req, obj)
        elif req.kind == K.VALUE:
            for row in req.changes.get("values", []):
                obj = PropertyObject.objects.filter(pk=row["object_id"], status=PropertyObject.Status.ACTIVE).first()
                if obj is None:
                    raise HolderError(f"Объект {row['reg_number']} исключён из реестра")
                PropertyValue.objects.create(
                    object=obj, kind=row["kind"], amount=Decimal(row["amount"]), date=date.fromisoformat(row["date"]),
                    depreciation=Decimal(row["depreciation"]) if row.get("depreciation") is not None else None,
                    basis=basis,
                )
            if req.object_id:
                _attach_files(req, req.object)
        elif req.kind == K.DISPOSAL:
            obj = req.object
            if obj is None:
                raise HolderError("Объект удалён")
            exclude_object(obj, kind=req.changes["kind"], day=req.effective_date, basis=basis, author=reviewer,
                           note=_note(req))
            _attach_files(req, obj)
        elif req.kind == K.NEW:
            _check_cadastral(req.subsystem, req.changes.get("cadastral_number") or "")
            fields, attrs = {}, {}
            for key, value in req.changes.items():
                if key.startswith(history.ATTR_PREFIX):
                    attrs[key[len(history.ATTR_PREFIX):]] = value
                elif key in DECIMAL_FIELDS:
                    fields[key] = Decimal(value)
                else:
                    fields[key] = value
            obj = include_object(req.subsystem, kind=req.object_kind, fields={**fields, "holder": req.holder},
                                 attrs=attrs, included_at=req.effective_date, basis=basis, author=reviewer)
            obj.versions.update(note=_note(req))
            PropertyRight.objects.create(object=obj, kind=req.right_kind, holder=req.holder,
                                         date_from=req.effective_date, basis=basis)
            req.object = obj
            req.result_object = obj
            _attach_files(req, obj)
    except history.HistoryError as exc:
        raise HolderError(str(exc)) from None
    req.status = S.ACCEPTED
    req.reviewer = reviewer
    req.reviewed_at = timezone.now()
    req.review_comment = comment.strip()
    req.basis = basis
    req.save()
    _notify(req.author, req, f"Заявка № {req.number} принята",
            "Изменения внесены в реестр." + (f" {req.review_comment}" if req.review_comment else ""), level="success")
    return req


@transaction.atomic
def reject(req: HolderRequest, reviewer, comment: str) -> HolderRequest:
    req = HolderRequest.objects.select_for_update().get(pk=req.pk)
    if req.status != S.SUBMITTED:
        raise HolderError("Заявка уже рассмотрена или отозвана")
    if not comment.strip():
        raise HolderError("Укажите причину отклонения")
    req.status = S.REJECTED
    req.reviewer = reviewer
    req.reviewed_at = timezone.now()
    req.review_comment = comment.strip()
    req.save(update_fields=["status", "reviewer", "reviewed_at", "review_comment"])
    _notify(req.author, req, f"Заявка № {req.number} отклонена", req.review_comment, level="warning")
    return req


@transaction.atomic
def withdraw(req: HolderRequest, user) -> HolderRequest:
    req = HolderRequest.objects.select_for_update().get(pk=req.pk)
    if req.status != S.SUBMITTED:
        raise HolderError("Отозвать можно только заявку на рассмотрении")
    req.status = S.WITHDRAWN
    req.reviewed_at = timezone.now()
    req.save(update_fields=["status", "reviewed_at"])
    return req


# --- массовая подача стоимости (XLSX) ----------------------------------------

VALUE_HEADERS = ("Реестровый номер", "Наименование", "Вид стоимости", "В реестре, руб.", "На дату",
                 "Новая сумма, руб.", "Амортизация, руб.")
VALUE_LABELS = {PropertyValue.Kind(k).label.lower(): k for k in VALUE_KINDS}


def value_template(subsystem, subjects) -> bytes:
    """Таблица для годовой сверки: свои объекты × балансовая и остаточная стоимость из реестра."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Стоимость"
    ws.append(VALUE_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    fill = PatternFill("solid", fgColor="FFF2CC")
    objects = own_objects(subsystem, subjects).filter(status=PropertyObject.Status.ACTIVE).order_by("reg_number")
    for obj in objects:
        current = latest_values(obj)
        for kind in VALUE_KINDS:
            value = current.get(kind)
            ws.append([obj.reg_number, obj.name, PropertyValue.Kind(kind).label,
                       float(value.amount) if value else None, value.date if value else None, None, None])
            ws.cell(ws.max_row, 5).number_format = "DD.MM.YYYY"
            for col in (6, 7):
                ws.cell(ws.max_row, col).fill = fill
    for col, width in zip("ABCDEFG", (14, 48, 22, 18, 12, 18, 18), strict=True):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def parse_values(subsystem, subjects, content: bytes) -> tuple[list[dict], list[str], int]:
    """Строки с новой суммой → (строки для заявки, ошибки с номером строки, пропущено без изменений)."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 — openpyxl бросает разные исключения на повреждённый файл
        return [], ["Не удалось прочитать файл: нужна таблица XLSX"], 0
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [str(h or "").strip().lower() for h in next(rows, [])]
    need = {"reg": "реестровый номер", "kind": "вид стоимости", "amount": "новая сумма, руб.",
            "depr": "амортизация, руб."}
    cols = {}
    for key, title in need.items():
        if title in header:
            cols[key] = header.index(title)
        elif key != "depr":
            return [], [f"В таблице нет столбца «{title[:1].upper() + title[1:]}»"], 0
    own = {o.reg_number: o for o in own_objects(subsystem, subjects).filter(status=PropertyObject.Status.ACTIVE)}
    result, errors, skipped = [], [], 0
    for line, row in enumerate(rows, start=2):
        if row is None or all(v in (None, "") for v in row):
            continue
        reg = str(row[cols["reg"]] or "").strip()
        amount = row[cols["amount"]] if cols["amount"] < len(row) else None
        if amount in (None, ""):
            skipped += 1
            continue
        obj = own.get(reg)
        if obj is None:
            errors.append(f"Строка {line}: объект «{reg}» не найден среди ваших объектов")
            continue
        kind = VALUE_LABELS.get(str(row[cols["kind"]] or "").strip().lower())
        if kind is None:
            errors.append(f"Строка {line}: вид стоимости — «Балансовая стоимость» или «Остаточная стоимость»")
            continue
        depreciation = row[cols["depr"]] if "depr" in cols and cols["depr"] < len(row) else None
        try:
            _decimal(amount, "сумма")
            _decimal(depreciation, "амортизация")
        except HolderError as exc:
            errors.append(f"Строка {line}: {exc}")
            continue
        result.append({"object": obj, "kind": kind, "amount": amount, "depreciation": depreciation})
    wb.close()
    if not result and not errors:
        errors.append("В таблице не заполнен ни один столбец «Новая сумма, руб.»")
    return result, errors, skipped

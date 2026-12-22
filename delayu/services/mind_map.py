"""Карта задач: дерево узлов и привязки к Ганту, модулям и справочникам."""
from __future__ import annotations

import os
from urllib.parse import urlparse

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from delayu.menu import MENU_SECTIONS
from delayu.models import (
    MindBinding,
    MindCheckpoint,
    MindLink,
    MindMap,
    MindNode,
    MindNodeFile,
    MindNodeLink,
    ModuleCatalog,
    NSIClassifier,
    SubsystemModule,
    TaskAttachment,
    TaskItem,
    TaskReference,
)

_FILE_TYPES = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".txt",
    ".md",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".csv",
    ".zip",
}
_FILE_LIMIT = 12 * 1024 * 1024

SHEET = (
    {
        "title": "Земля",
        "color": "green",
        "children": (
            {"title": "Book+"},
            {"title": "Дену"},
            {"title": "ДМС"},
        ),
    },
    {
        "title": "Кочан",
        "color": "blue",
        "children": (
            {"title": "Сайт"},
            {"title": "Сайт ЛТ"},
            {"title": "Сайт Умный дом"},
            {"title": "Продвижение"},
        ),
    },
    {
        "title": "Крупный",
        "color": "amber",
        "body": "На листе это нумерованный список. Непрочитанные пункты допишите сами.",
        "children": (
            {"title": "ДЛТ"},
            {"title": "Аренда"},
            {"title": "АМС"},
            {"title": "Архитектура"},
        ),
    },
    {"title": "Аренда", "color": "slate"},
    {
        "title": "Дом",
        "color": "violet",
        "children": (
            {"title": "Видеонаблюдение"},
            {"title": "Город 11.11"},
            {"title": "Школа 09.11"},
            {"title": "Ремонт"},
            {"title": "Охрана"},
        ),
    },
    {"title": "Гант", "color": "blue", "shape": "hub", "module": "M11"},
    {
        "title": "Роль",
        "color": "slate",
        "children": (
            {"title": "Надо с Умных"},
            {"title": "Получить другие"},
        ),
    },
    {"title": "Делаю", "color": "blue"},
    {"title": "HR", "color": "amber"},
)

SHEET_NOTE = (
    "Ветки сняты с рукописного листа. Почерк внутри веток не переносился дословно: "
    "названия можно поправить, а скан листа положить фоном."
)


def _height(spec: dict) -> int:
    children = spec.get("children") or ()
    if not children:
        return 1
    return sum(_height(child) for child in children)


def _module_url(code: str) -> str:
    for section in MENU_SECTIONS:
        for item in section["items"]:
            codes = item.get("codes") or []
            if codes and codes[0] == code:
                try:
                    href = reverse(item["url_name"])
                except NoReverseMatch:
                    return ""
                return href + (item.get("url_query") or "")
    return ""


def module_choices(subsystem) -> list[dict]:
    enabled = set(
        SubsystemModule.objects.filter(subsystem=subsystem, enabled=True).values_list(
            "module__code", flat=True
        )
    )
    names = dict(ModuleCatalog.objects.filter(code__in=enabled).values_list("code", "name"))
    rows = []
    seen = set()
    for section in MENU_SECTIONS:
        for item in section["items"]:
            codes = item.get("codes") or []
            if not codes:
                continue
            code = codes[0]
            if code not in enabled or code in seen:
                continue
            seen.add(code)
            rows.append({"code": code, "label": item.get("label") or names.get(code) or code})
    for code in sorted(enabled - seen):
        rows.append({"code": code, "label": names.get(code) or code})
    return rows


def binding_payload(binding: MindBinding) -> dict:
    href = ""
    label = binding.label
    if binding.kind == MindBinding.Kind.TASK and binding.task_id:
        label = label or binding.task.title
        href = reverse("platform-task-edit", args=[binding.task_id])
    elif binding.kind == MindBinding.Kind.MODULE and binding.module_code:
        href = _module_url(binding.module_code)
        label = label or binding.module_code
    elif binding.kind == MindBinding.Kind.NSI and binding.classifier_id:
        label = label or binding.classifier.name
        href = reverse("platform-nsi-detail", args=[binding.classifier_id])
    return {
        "id": binding.pk,
        "kind": binding.kind,
        "label": label,
        "href": href,
        "task_id": binding.task_id,
        "module_code": binding.module_code,
        "classifier_id": binding.classifier_id,
    }


def _iso(value) -> str:
    return value.isoformat() if value else ""


def snapshot(mind_map: MindMap, *, tasks=None, modules=None, directories=None, can_edit=False) -> dict:
    nodes = []
    for node in mind_map.nodes.prefetch_related(
        "bindings__task", "bindings__classifier", "checkpoints", "urls", "files"
    ):
        nodes.append(
            {
                "id": node.pk,
                "parent": node.parent_id,
                "title": node.title,
                "body": node.body,
                "kind": node.kind,
                "shape": node.shape,
                "color": node.color,
                "x": node.x,
                "y": node.y,
                "start_on": _iso(node.start_on),
                "due_on": _iso(node.due_on),
                "progress": node.progress,
                "priority": node.priority,
                "tag": node.tag,
                "framed": node.framed,
                "folded": node.folded,
                "floating": node.floating,
                "effort_hours": node.effort_hours,
                "edge_source_side": node.edge_source_side,
                "edge_source_at": node.edge_source_at,
                "edge_target_side": node.edge_target_side,
                "edge_target_at": node.edge_target_at,
                "edge_width": node.edge_width,
                "edge_bend": node.edge_bend,
                "edge_color": node.edge_color,
                "edge_pattern": node.edge_pattern,
                "edge_motion": node.edge_motion,
                "edge_route": node.edge_route,
                "urls": [
                    {"id": item.pk, "url": item.url, "label": item.label}
                    for item in node.urls.all()
                ],
                "files": [
                    {"id": item.pk, "name": item.name, "url": item.file.url}
                    for item in node.files.all()
                ],
                "bindings": [binding_payload(item) for item in node.bindings.all()],
                "checkpoints": [
                    {
                        "id": point.pk,
                        "title": point.title,
                        "due_on": point.due_on.isoformat(),
                        "done": point.done,
                    }
                    for point in node.checkpoints.all()
                ],
            }
        )
    links = [
        {
            "id": link.pk,
            "source": link.source_id,
            "target": link.target_id,
            "kind": link.kind,
            "label": link.label or link.get_kind_display(),
            "source_side": link.source_side,
            "source_at": link.source_at,
            "target_side": link.target_side,
            "target_at": link.target_at,
            "width": link.width,
            "bend": link.bend,
            "color": link.color,
            "pattern": link.pattern,
            "motion": link.motion,
            "route": link.route,
        }
        for link in mind_map.links.all()
    ]
    return {
        "map": {
            "id": mind_map.pk,
            "title": mind_map.title,
            "note": mind_map.note,
            "status": mind_map.status,
            "start_on": _iso(mind_map.start_on),
            "due_on": _iso(mind_map.due_on),
            "background": mind_map.background.url if mind_map.background else "",
        },
        "can_edit": can_edit,
        "nodes": nodes,
        "links": links,
        "tasks": tasks or [],
        "modules": modules or [],
        "directories": directories or [],
    }


def task_choices(subsystem, mind_map: MindMap) -> list[dict]:
    bound = MindBinding.objects.filter(node__mind_map=mind_map, task__isnull=False).values_list(
        "task_id", flat=True
    )
    rows = TaskItem.objects.filter(subsystem=subsystem).order_by("-created_at")[:300]
    seen = {}
    for task in rows:
        seen[task.pk] = task.title
    for task in TaskItem.objects.filter(pk__in=bound):
        seen[task.pk] = task.title
    return [{"id": pk, "title": title} for pk, title in seen.items()]


def directory_choices(subsystem) -> list[dict]:
    return [
        {"id": row.pk, "name": row.name}
        for row in NSIClassifier.objects.filter(subsystem=subsystem, is_active=True).order_by("name")
    ]


def child_kind(parent: MindNode | None, requested: str = "") -> str:
    allowed = {code for code, _label in MindNode.Kind.choices}
    if requested in allowed:
        return requested
    if parent is None:
        return MindNode.Kind.PROJECT
    if parent.kind == MindNode.Kind.PROJECT or parent.parent_id is None:
        return MindNode.Kind.TASK
    return MindNode.Kind.SUBTASK


def _create_node(mind_map, spec, parent, x, y, color):
    node = MindNode.objects.create(
        mind_map=mind_map,
        parent=parent,
        title=spec["title"][:255],
        body=(spec.get("body") or "")[:4000],
        kind=child_kind(parent, spec.get("kind") or ""),
        shape=spec.get("shape") or MindNode.Shape.BRANCH,
        color=spec.get("color") or color,
        x=int(x),
        y=int(y),
    )
    module = spec.get("module")
    if module:
        MindBinding.objects.create(
            node=node,
            kind=MindBinding.Kind.MODULE,
            module_code=module,
            label=spec["title"][:255],
        )
    cursor = y
    for child in spec.get("children") or ():
        _create_node(mind_map, child, node, x + 240, cursor, node.color)
        cursor += _height(child) * 64
    return node


def seed_sheet(subsystem) -> MindMap:
    mind_map = MindMap.objects.create(subsystem=subsystem, title="Лист задач", note=SHEET_NOTE)
    MindNode.objects.create(
        mind_map=mind_map,
        title="Лист",
        kind=MindNode.Kind.PROJECT,
        shape=MindNode.Shape.HUB,
        color="slate",
        x=40,
        y=280,
    )
    root = mind_map.nodes.get(parent__isnull=True)
    y = 40
    for spec in SHEET:
        _create_node(mind_map, spec, root, 280, y, spec.get("color") or "blue")
        y += _height(spec) * 64 + 28
    return mind_map


def would_cycle(node: MindNode, new_parent: MindNode | None) -> bool:
    current = new_parent
    seen = set()
    while current and current.pk not in seen:
        if current.pk == node.pk:
            return True
        seen.add(current.pk)
        current = current.parent
    return False


def bind_task(node: MindNode, task: TaskItem) -> MindBinding:
    binding, _created = MindBinding.objects.update_or_create(
        node=node,
        kind=MindBinding.Kind.TASK,
        defaults={"task": task, "classifier": None, "module_code": "", "label": task.title[:255]},
    )
    return binding


def create_gantt_task(node: MindNode, subsystem, user) -> TaskItem:
    existing = node.bindings.filter(kind=MindBinding.Kind.TASK, task__isnull=False).select_related("task").first()
    if existing:
        sync_gantt(node)
        return existing.task
    today = timezone.localdate()
    start = node.start_on or node.due_on or today
    due = node.due_on or start
    span = max(1, (due - start).days + 1)
    task = TaskItem.objects.create(
        subsystem=subsystem,
        title=node.title[:255],
        description=node.body,
        start_date=start,
        due_date=due,
        duration_days=span,
        assignee=user,
    )
    bind_task(node, task)
    sync_gantt(node)
    return task


def sync_gantt(node: MindNode) -> None:
    binding = node.bindings.filter(kind=MindBinding.Kind.TASK, task__isnull=False).select_related("task").first()
    if not binding:
        return
    task = binding.task
    task.title = node.title[:255]
    task.description = node.body
    if node.start_on:
        task.start_date = node.start_on
    if node.due_on:
        task.due_date = node.due_on
    if task.start_date and task.due_date and task.due_date >= task.start_date:
        task.duration_days = (task.due_date - task.start_date).days + 1
    task.effort_hours = node.effort_hours
    if node.progress >= 100:
        task.completed_at = timezone.now()
        task.kanban_column = TaskItem.KanbanColumn.DONE
    elif task.completed_at:
        task.completed_at = None
        if task.kanban_column == TaskItem.KanbanColumn.DONE:
            task.kanban_column = TaskItem.KanbanColumn.IN_PROGRESS
    task.save()
    binding.label = task.title[:255]
    binding.save(update_fields=["label"])
    _sync_task_resources(node, task)


def _sync_task_resources(node: MindNode, task: TaskItem) -> None:
    task.references.all().delete()
    TaskReference.objects.bulk_create(
        [TaskReference(task=task, url=item.url, label=item.label) for item in node.urls.all()]
    )
    wanted = {item.name: item for item in node.files.all()}
    for row in list(task.attachments.all()):
        if row.name not in wanted:
            row.delete()
    have = set(task.attachments.values_list("name", flat=True))
    for name, item in wanted.items():
        if name in have or not item.file:
            continue
        TaskAttachment.objects.create(task=task, file=item.file.name, name=name)


def add_node_url(node: MindNode, url: str, label: str = "") -> MindNodeLink:
    raw = (url or "").strip()
    if len(raw) > 500:
        raise ValueError("Ссылка слишком длинная.")
    try:
        URLValidator(schemes=["http", "https"])(raw)
    except ValidationError:
        raise ValueError("Нужна ссылка http или https.")
    if node.urls.count() >= 12:
        raise ValueError("Ссылок уже двенадцать.")
    host = (urlparse(raw).netloc or raw)[:120]
    return MindNodeLink.objects.create(node=node, url=raw, label=(label or host)[:120])


def add_node_file(node: MindNode, upload) -> str:
    if upload is None:
        return "Файл не выбран."
    if getattr(upload, "size", 0) > _FILE_LIMIT:
        return "Файл больше 12 МБ."
    ext = os.path.splitext(upload.name or "")[1].lower()
    if ext not in _FILE_TYPES:
        return "Такой тип файла не принимается."
    if node.files.count() >= 8:
        return "Файлов уже восемь."
    name = os.path.basename(upload.name or "file")[:120]
    MindNodeFile.objects.create(node=node, file=upload, name=name)
    return ""


def add_link(mind_map: MindMap, source: MindNode, target: MindNode, kind: str, label: str = "") -> MindLink:
    if source.pk == target.pk:
        raise ValueError("Задача не связывается сама с собой.")
    if kind not in {code for code, _name in MindLink.Kind.choices}:
        kind = MindLink.Kind.DEPENDS
    link, _created = MindLink.objects.get_or_create(
        source=source,
        target=target,
        kind=kind,
        defaults={"mind_map": mind_map, "label": label[:128]},
    )
    if label and link.label != label[:128]:
        link.label = label[:128]
        link.save(update_fields=["label"])
    return link


def place_link(link: MindLink, end: str, side: str, at) -> None:
    """Ставит конец связи на сторону блока: at от 0 до 1 вдоль этой стороны."""
    if end not in {"source", "target"}:
        raise ValueError("Конец связи не выбран.")
    if side not in {"top", "right", "bottom", "left"}:
        raise ValueError("Край блока не выбран.")
    try:
        spot = float(at)
    except (TypeError, ValueError):
        raise ValueError("Точка связи не разобрана.")
    spot = max(0.0, min(1.0, spot))
    if end == "source":
        link.source_side = side
        link.source_at = spot
        link.save(update_fields=["source_side", "source_at"])
        return
    link.target_side = side
    link.target_at = spot
    link.save(update_fields=["target_side", "target_at"])


def place_edge(node: MindNode, end: str, side: str, at) -> None:
    if node.parent_id is None:
        raise ValueError("У блока нет входящей связи.")
    if end not in {"source", "target"}:
        raise ValueError("Конец связи не выбран.")
    if side not in {"top", "right", "bottom", "left"}:
        raise ValueError("Край блока не выбран.")
    try:
        spot = float(at)
    except (TypeError, ValueError):
        raise ValueError("Точка связи не разобрана.")
    spot = max(0.0, min(1.0, spot))
    if end == "source":
        node.edge_source_side = side
        node.edge_source_at = spot
        node.save(update_fields=["edge_source_side", "edge_source_at"])
        return
    node.edge_target_side = side
    node.edge_target_at = spot
    node.save(update_fields=["edge_target_side", "edge_target_at"])


def style_edge(node: MindNode, data: dict) -> None:
    if node.parent_id is None:
        raise ValueError("У блока нет входящей связи.")
    try:
        width = int(data.get("width"))
        bend = int(data.get("bend"))
    except (TypeError, ValueError):
        raise ValueError("Вид связи не разобран.")
    color = data.get("color") or ""
    pattern = data.get("pattern") or ""
    motion = data.get("motion") or ""
    route = data.get("route") or ""
    if (
        width not in {1, 2, 4}
        or bend not in {24, 48, 90}
        or color not in {"", "orange", "red", "blue", "green", "amber", "violet", "slate"}
        or pattern not in {"solid", "dashed", "dotted"}
        or motion not in {"", "flow", "pulse"}
        or route not in {"tree", "curve", "straight", "elbow"}
    ):
        raise ValueError("Такого вида связи нет.")
    node.edge_width = width
    node.edge_bend = bend
    node.edge_color = color
    node.edge_pattern = pattern
    node.edge_motion = motion
    node.edge_route = route
    node.save(
        update_fields=["edge_width", "edge_bend", "edge_color", "edge_pattern", "edge_motion", "edge_route"]
    )


def style_link(link: MindLink, data: dict) -> None:
    """Толщина, изгиб, цвет, штрих, анимация и способ проведения линии."""
    try:
        width = int(data.get("width"))
        bend = int(data.get("bend"))
    except (TypeError, ValueError):
        raise ValueError("Вид связи не разобран.")
    color = data.get("color") or ""
    pattern = data.get("pattern") or ""
    motion = data.get("motion") or ""
    route = data.get("route") or ""
    if (
        width not in {1, 2, 4}
        or bend not in {24, 48, 90}
        or color not in {"", "orange", "red", "blue", "green", "amber", "violet", "slate"}
        or pattern not in {"solid", "dashed", "dotted"}
        or motion not in {"", "flow", "pulse"}
        or route not in {"curve", "straight", "elbow"}
    ):
        raise ValueError("Такого вида связи нет.")
    link.width = width
    link.bend = bend
    link.color = color
    link.pattern = pattern
    link.motion = motion
    link.route = route
    link.save(update_fields=["width", "bend", "color", "pattern", "motion", "route"])


def add_checkpoint(node: MindNode, title: str, due_on) -> MindCheckpoint:
    return MindCheckpoint.objects.create(
        node=node,
        title=(title or "Контрольная точка")[:255],
        due_on=due_on,
    )


def bind_module(node: MindNode, code: str, label: str) -> MindBinding:
    binding, _created = MindBinding.objects.update_or_create(
        node=node,
        kind=MindBinding.Kind.MODULE,
        defaults={"module_code": code[:8], "task": None, "classifier": None, "label": label[:255]},
    )
    return binding


def bind_directory(node: MindNode, classifier: NSIClassifier) -> MindBinding:
    binding, _created = MindBinding.objects.update_or_create(
        node=node,
        kind=MindBinding.Kind.NSI,
        defaults={
            "classifier": classifier,
            "task": None,
            "module_code": "",
            "label": classifier.name[:255],
        },
    )
    return binding

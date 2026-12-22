"""Визуальная карта задач с привязкой к Ганту, модулям и справочникам."""
import json

from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import TemplateView

from delayu.mixins import ModulePermissionMixin
from delayu.models import (
    MindCheckpoint,
    MindLink,
    MindMap,
    MindNode,
    MindNodeFile,
    MindNodeLink,
    NSIClassifier,
    TaskItem,
)
from delayu.services.access import user_can
from delayu.services.mind_map import (
    add_checkpoint,
    add_link,
    add_node_file,
    add_node_url,
    place_edge,
    place_link,
    style_edge,
    style_link,
    bind_directory,
    bind_module,
    bind_task,
    child_kind,
    create_gantt_task,
    directory_choices,
    module_choices,
    seed_sheet,
    snapshot,
    sync_gantt,
    task_choices,
    would_cycle,
)
from delayu.services.workplace import log_activity
from delayu.views_platform import _ctx_membership


def _can_edit(user) -> bool:
    return user_can(user, "M11", "change") or user_can(user, "M08", "change")


class MindMapListView(ModulePermissionMixin, TemplateView):
    module_code = "M11"
    template_name = "platform/workplace/mind_maps.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subsystem = _ctx_membership(self).subsystem
        ctx["page_title"] = "Карта задач"
        ctx["maps"] = subsystem.mind_maps.all()
        ctx["can_edit"] = _can_edit(self.request.user)
        return ctx

    def post(self, request, *args, **kwargs):
        if not _can_edit(request.user):
            raise PermissionDenied("Нет права менять карту задач")
        subsystem = _ctx_membership(self).subsystem
        if request.POST.get("action") == "delete":
            mind_map = get_object_or_404(MindMap, pk=request.POST.get("pk"), subsystem=subsystem)
            mind_map.delete()
            return redirect("platform-mind-maps")
        if request.POST.get("action") == "seed":
            mind_map = seed_sheet(subsystem)
        else:
            title = (request.POST.get("title") or "").strip() or "Карта задач"
            mind_map = MindMap.objects.create(subsystem=subsystem, title=title[:255])
            MindNode.objects.create(
                mind_map=mind_map,
                title=title[:255],
                kind=MindNode.Kind.PROJECT,
                shape=MindNode.Shape.HUB,
                color="slate",
                x=80,
                y=80,
            )
        return redirect("platform-mind-map", pk=mind_map.pk)


class MindMapEditorView(ModulePermissionMixin, TemplateView):
    module_code = "M11"
    template_name = "platform/workplace/mind_map.html"

    def _map(self):
        subsystem = _ctx_membership(self).subsystem
        return get_object_or_404(MindMap, pk=self.kwargs["pk"], subsystem=subsystem)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        mind_map = self._map()
        subsystem = mind_map.subsystem
        ctx["page_title"] = mind_map.title
        ctx["mind_map"] = mind_map
        ctx["can_edit"] = _can_edit(self.request.user)
        ctx["payload"] = snapshot(
            mind_map,
            tasks=task_choices(subsystem, mind_map),
            modules=module_choices(subsystem),
            directories=directory_choices(subsystem),
            can_edit=ctx["can_edit"],
        )
        return ctx

    def post(self, request, *args, **kwargs):
        mind_map = self._map()
        if not _can_edit(request.user):
            return JsonResponse({"ok": False, "error": "Нет права менять карту."}, status=403)
        if request.POST.get("action") == "background":
            upload = request.FILES.get("background")
            if upload:
                _store_background(mind_map, upload)
            return redirect("platform-mind-map", pk=mind_map.pk)
        if request.POST.get("action") == "rename":
            _save_project(mind_map, request.POST)
            return redirect("platform-mind-map", pk=mind_map.pk)
        if request.POST.get("action") == "delete_project":
            mind_map.delete()
            return redirect("platform-mind-maps")
        if request.POST.get("action") == "add_file":
            node = _node(mind_map, request.POST.get("id"))
            error = add_node_file(node, request.FILES.get("file"))
            if error:
                return JsonResponse({"ok": False, "error": error}, status=400)
            sync_gantt(node)
            subsystem = mind_map.subsystem
            return JsonResponse(
                {
                    "ok": True,
                    **snapshot(
                        mind_map,
                        tasks=task_choices(subsystem, mind_map),
                        modules=module_choices(subsystem),
                        directories=directory_choices(subsystem),
                        can_edit=True,
                    ),
                }
            )
        try:
            data = json.loads(request.body.decode() or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "Запрос не разобран."}, status=400)
        error = _apply(mind_map, request.user, data)
        if error:
            return JsonResponse({"ok": False, "error": error}, status=400)
        mind_map.save(update_fields=["updated_at"])
        subsystem = mind_map.subsystem
        return JsonResponse(
            {
                "ok": True,
                **snapshot(
                    mind_map,
                    tasks=task_choices(subsystem, mind_map),
                    modules=module_choices(subsystem),
                    directories=directory_choices(subsystem),
                    can_edit=True,
                ),
            }
        )


def _store_background(mind_map, upload):
    name = (upload.name or "").lower()
    if name.endswith(".pdf"):
        import pymupdf
        from django.core.files.base import ContentFile

        document = pymupdf.open(stream=upload.read(), filetype="pdf")
        pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(0.7, 0.7), alpha=False)
        mind_map.background.save("sheet.png", ContentFile(pixmap.tobytes("png")), save=False)
    else:
        mind_map.background = upload
    mind_map.save(update_fields=["background", "updated_at"])


def _node(mind_map, pk):
    return get_object_or_404(MindNode, pk=pk, mind_map=mind_map)


def _clear_copy_shift(node):
    """Сдвиг копии вправо от ветки, на той же высоте, мимо уже занятых мест."""
    branch = []
    pending = [node]
    seen = set()
    while pending:
        current = pending.pop()
        if current.pk in seen:
            continue
        seen.add(current.pk)
        branch.append(current)
        pending.extend(current.children.all())
    others = [item for item in node.mind_map.nodes.all() if item.pk not in seen]
    dx = max(item.x for item in branch) + 260 - node.x
    dy = 0
    for _ in range(8):
        blocked = False
        for item in branch:
            landed_x = item.x + dx
            landed_y = item.y + dy
            for other in others:
                if abs(other.x - landed_x) < 200 and abs(other.y - landed_y) < 72:
                    blocked = True
                    break
            if blocked:
                break
        if not blocked:
            break
        dx += 260
    return dx, dy


def _duplicate_branch(node, parent=None, dx=36, dy=36, suffix=True):
    copy = MindNode.objects.create(
        mind_map=node.mind_map,
        parent=node.parent if suffix else parent,
        title=(node.title + (" копия" if suffix else ""))[:255],
        body=node.body,
        kind=node.kind,
        shape=node.shape,
        color=node.color,
        start_on=node.start_on,
        due_on=node.due_on,
        progress=node.progress,
        priority=node.priority,
        tag=node.tag,
        framed=node.framed,
        folded=node.folded,
        floating=node.floating if suffix else False,
        effort_hours=node.effort_hours,
        edge_source_side=node.edge_source_side,
        edge_source_at=node.edge_source_at,
        edge_target_side=node.edge_target_side,
        edge_target_at=node.edge_target_at,
        edge_width=node.edge_width,
        edge_bend=node.edge_bend,
        edge_color=node.edge_color,
        edge_pattern=node.edge_pattern,
        edge_motion=node.edge_motion,
        edge_route=node.edge_route,
        x=node.x + dx,
        y=node.y + dy,
    )
    for item in node.urls.all():
        MindNodeLink.objects.create(node=copy, url=item.url, label=item.label)
    for child in node.children.all():
        _duplicate_branch(child, copy, dx, dy, False)
    return copy


def _parse_date(value):
    raw = (value or "").strip()
    if not raw:
        return None
    from datetime import date

    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return False


def _save_project(mind_map, data):
    title = (data.get("title") or "").strip()
    if title:
        mind_map.title = title[:255]
    status = data.get("status") or mind_map.status
    if status in {code for code, _label in MindMap.Status.choices}:
        mind_map.status = status
    start_on = _parse_date(data.get("start_on"))
    due_on = _parse_date(data.get("due_on"))
    if start_on is not False:
        mind_map.start_on = start_on
    if due_on is not False:
        mind_map.due_on = due_on
    note = data.get("note")
    if note is not None:
        mind_map.note = str(note)[:4000]
    mind_map.save()


def _apply(mind_map, user, data) -> str:
    action = data.get("action") or ""
    subsystem = mind_map.subsystem
    if action == "create":
        parent = None
        if data.get("parent"):
            parent = _node(mind_map, data["parent"])
        floating = bool(data.get("floating"))
        if floating:
            parent = None
        kind = child_kind(parent, data.get("kind") or "")
        title = (data.get("title") or "").strip()
        if not title:
            title = {
                MindNode.Kind.SUBTASK: "Подзадача",
                MindNode.Kind.MILESTONE: "Контрольный срок",
                MindNode.Kind.NOTE: "Заметка",
                MindNode.Kind.PROJECT: "Проект",
                MindNode.Kind.CALLOUT: "Выноска",
                MindNode.Kind.SUMMARY: "Сводка",
            }.get(kind, "Свободная тема" if floating else "Задача")
        due_on = _parse_date(data.get("due_on"))
        if due_on is False:
            return "Срок указан неверно."
        fallback_x = parent.x + 240 if parent else 80
        fallback_y = parent.y + 72 if parent else 80
        MindNode.objects.create(
            mind_map=mind_map,
            parent=parent,
            title=title[:255],
            kind=kind,
            shape=(
                MindNode.Shape.NOTE
                if kind in {MindNode.Kind.MILESTONE, MindNode.Kind.NOTE, MindNode.Kind.CALLOUT}
                else MindNode.Shape.BRANCH
            ),
            color=parent.color if parent else "blue",
            due_on=due_on,
            floating=floating,
            x=int(data["x"]) if data.get("x") is not None else fallback_x,
            y=int(data["y"]) if data.get("y") is not None else fallback_y,
        )
        return ""
    if action == "insert_parent":
        node = _node(mind_map, data.get("id"))
        kind = MindNode.Kind.TASK
        if node.kind == MindNode.Kind.PROJECT:
            kind = MindNode.Kind.PROJECT
            node.kind = MindNode.Kind.TASK
        created = MindNode.objects.create(
            mind_map=mind_map,
            parent=node.parent,
            title=(data.get("title") or "Задача")[:255],
            kind=kind,
            shape=MindNode.Shape.HUB if kind == MindNode.Kind.PROJECT else MindNode.Shape.BRANCH,
            color=node.color,
            x=max(8, node.x - 220),
            y=node.y,
        )
        node.parent = created
        node.x = created.x + 240
        node.save()
        return ""
    if action == "update":
        node = _node(mind_map, data.get("id"))
        title = (data.get("title") or "").strip()
        if title:
            node.title = title[:255]
        if "body" in data:
            node.body = (data.get("body") or "")[:4000]
        kind = data.get("kind") or node.kind
        if kind in {code for code, _label in MindNode.Kind.choices}:
            node.kind = kind
        shape = data.get("shape") or node.shape
        if shape in dict(MindNode.Shape.choices):
            node.shape = shape
        color = data.get("color") or node.color
        if color in {"blue", "green", "amber", "slate", "violet"}:
            node.color = color
        if "start_on" in data or "due_on" in data:
            start_on = _parse_date(data.get("start_on")) if "start_on" in data else node.start_on
            due_on = _parse_date(data.get("due_on")) if "due_on" in data else node.due_on
            if start_on is False or due_on is False:
                return "Срок указан неверно."
            if "start_on" in data:
                node.start_on = start_on
            if "due_on" in data:
                node.due_on = due_on
        if "progress" in data:
            try:
                progress = int(data.get("progress"))
            except (TypeError, ValueError):
                return "Готовность указывается числом от 0 до 100."
            node.progress = min(100, max(0, progress))
        if "priority" in data:
            try:
                priority = int(data.get("priority") or node.priority)
            except (TypeError, ValueError):
                priority = node.priority
            if priority in {1, 2, 3}:
                node.priority = priority
        if "tag" in data:
            node.tag = (data.get("tag") or "")[:64]
        if "effort_hours" in data:
            raw = data.get("effort_hours")
            if raw in (None, "", 0, "0"):
                node.effort_hours = None
            else:
                try:
                    hours = int(raw)
                except (TypeError, ValueError):
                    return "Время решения указывается в часах."
                if hours < 1 or hours > 999:
                    return "Время решения — от 1 до 999 часов."
                node.effort_hours = hours
        if "framed" in data:
            node.framed = bool(data.get("framed"))
        if "folded" in data:
            node.folded = bool(data.get("folded"))
        node.save()
        sync_gantt(node)
        return ""
    if action == "move":
        node = _node(mind_map, data.get("id"))
        node.x = int(data.get("x") or 0)
        node.y = int(data.get("y") or 0)
        node.save(update_fields=["x", "y"])
        return ""
    if action == "move_many":
        for item in (data.get("nodes") or [])[:300]:
            node = _node(mind_map, item.get("id"))
            node.x = max(8, int(item.get("x") or 0))
            node.y = max(8, int(item.get("y") or 0))
            node.save(update_fields=["x", "y"])
        return ""
    if action == "duplicate":
        node = _node(mind_map, data.get("id"))
        if "dx" in data or "dy" in data:
            try:
                dx = int(data.get("dx", 0))
                dy = int(data.get("dy", 0))
            except (TypeError, ValueError):
                return "Копия не сдвинулась: неверные координаты."
            dx = max(-4000, min(4000, dx))
            dy = max(-4000, min(4000, dy))
        else:
            dx, dy = _clear_copy_shift(node)
        _duplicate_branch(node, dx=dx, dy=dy)
        return ""
    if action == "reparent":
        node = _node(mind_map, data.get("id"))
        parent = _node(mind_map, data["parent"]) if data.get("parent") else None
        if parent and parent.mind_map_id != mind_map.pk:
            return "Ветка из другой карты."
        if would_cycle(node, parent):
            return "Ветка не может замкнуться сама на себя."
        node.parent = parent
        node.save(update_fields=["parent"])
        return ""
    if action == "delete":
        node = _node(mind_map, data.get("id"))
        if (
            node.parent_id is None
            and not node.floating
            and mind_map.nodes.filter(parent__isnull=True, floating=False).count() == 1
        ):
            return "Корневой узел остаётся на карте."
        node.delete()
        return ""
    if action == "bind_task":
        node = _node(mind_map, data.get("id"))
        task = get_object_or_404(TaskItem, pk=data.get("task_id"), subsystem=subsystem)
        bind_task(node, task)
        return ""
    if action == "bind_module":
        node = _node(mind_map, data.get("id"))
        code = (data.get("code") or "").strip()
        choices = {row["code"]: row["label"] for row in module_choices(subsystem)}
        if code not in choices:
            return "Такого модуля в контуре нет."
        bind_module(node, code, choices[code])
        return ""
    if action == "bind_nsi":
        node = _node(mind_map, data.get("id"))
        classifier = get_object_or_404(NSIClassifier, pk=data.get("classifier_id"), subsystem=subsystem)
        bind_directory(node, classifier)
        return ""
    if action == "create_task":
        node = _node(mind_map, data.get("id"))
        task = create_gantt_task(node, subsystem, user)
        log_activity(
            subsystem,
            user,
            "поставил задачу с карты",
            task.title,
            module_code="M11",
            link_path=reverse("platform-task-edit", args=[task.pk]),
        )
        return ""
    if action == "clear_binding":
        node = _node(mind_map, data.get("id"))
        node.bindings.filter(pk=data.get("binding_id")).delete()
        return ""
    if action == "add_link":
        source = _node(mind_map, data.get("source"))
        target = _node(mind_map, data.get("target"))
        try:
            add_link(mind_map, source, target, data.get("kind") or "", data.get("label") or "")
        except ValueError as exc:
            return str(exc)
        return ""
    if action == "move_edge":
        node = _node(mind_map, data.get("id"))
        try:
            place_edge(node, data.get("end") or "", data.get("side") or "", data.get("at"))
        except ValueError as exc:
            return str(exc)
        return ""
    if action == "style_edge":
        node = _node(mind_map, data.get("id"))
        try:
            style_edge(node, data)
        except ValueError as exc:
            return str(exc)
        return ""
    if action == "move_link":
        link = get_object_or_404(MindLink, pk=data.get("id"), mind_map=mind_map)
        try:
            place_link(link, data.get("end") or "", data.get("side") or "", data.get("at"))
        except ValueError as exc:
            return str(exc)
        return ""
    if action == "style_link":  # вид линии: размер, положение, цвет, штрих, анимация, исполнение
        link = get_object_or_404(MindLink, pk=data.get("id"), mind_map=mind_map)
        try:
            style_link(link, data)
        except ValueError as exc:
            return str(exc)
        return ""
    if action == "delete_link":
        mind_map.links.filter(pk=data.get("id")).delete()
        return ""
    if action == "add_url":
        node = _node(mind_map, data.get("id"))
        try:
            add_node_url(node, data.get("url") or "", data.get("label") or "")
        except ValueError as exc:
            return str(exc)
        sync_gantt(node)
        return ""
    if action == "delete_url":
        MindNodeLink.objects.filter(pk=data.get("url_id"), node__mind_map=mind_map).delete()
        if data.get("id"):
            sync_gantt(_node(mind_map, data.get("id")))
        return ""
    if action == "delete_file":
        MindNodeFile.objects.filter(pk=data.get("file_id"), node__mind_map=mind_map).delete()
        if data.get("id"):
            sync_gantt(_node(mind_map, data.get("id")))
        return ""
    if action == "add_checkpoint":
        node = _node(mind_map, data.get("id"))
        due_on = _parse_date(data.get("due_on"))
        if not due_on:
            return "У контрольной точки нужна дата."
        add_checkpoint(node, data.get("title") or "", due_on)
        return ""
    if action == "toggle_checkpoint":
        point = get_object_or_404(MindCheckpoint, pk=data.get("id"), node__mind_map=mind_map)
        point.done = not point.done
        point.save(update_fields=["done"])
        return ""
    if action == "delete_checkpoint":
        MindCheckpoint.objects.filter(pk=data.get("id"), node__mind_map=mind_map).delete()
        return ""
    return "Неизвестное действие."

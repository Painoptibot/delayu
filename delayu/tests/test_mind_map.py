"""Карта задач: лист, привязка к Ганту и отказ роли только с просмотром."""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from datetime import date

from delayu.models import (
    MindBinding,
    MindCheckpoint,
    MindLink,
    MindMap,
    MindNode,
    ModuleCatalog,
    Organization,
    Role,
    RoleModulePermission,
    Subsystem,
    SubsystemMembership,
    SubsystemModule,
    TaskItem,
)
from delayu.services.mind_map import seed_sheet

User = get_user_model()


class MindMapTests(TestCase):
    def setUp(self):
        self.sub = Subsystem.objects.create(
            code="map", name="Карта", status="active", industry_template="service"
        )
        org = Organization.objects.create(subsystem=self.sub, code="org", name="Орг")
        role = Role.objects.create(subsystem=self.sub, code="clerk", name="Оператор")
        module, _created = ModuleCatalog.objects.get_or_create(code="M11", defaults={"name": "Гант"})
        SubsystemModule.objects.create(subsystem=self.sub, module=module, enabled=True)
        RoleModulePermission.objects.create(
            role=role, module=module, can_view=True, can_create=True, can_change=True
        )
        user = User.objects.create_user("map_op", password="map-pass")
        SubsystemMembership.objects.create(
            user=user, subsystem=self.sub, organization=org, role=role, is_default=True
        )
        self.client.login(username="map_op", password="map-pass")

    def test_sheet_lands_branches_and_opens_the_editor(self):
        mind_map = seed_sheet(self.sub)
        titles = set(mind_map.nodes.values_list("title", flat=True))
        self.assertIn("Кочан", titles)
        self.assertIn("Гант", titles)
        self.assertIn("Дом", titles)
        gantt = mind_map.nodes.get(title="Гант")
        self.assertTrue(gantt.bindings.filter(kind=MindBinding.Kind.MODULE, module_code="M11").exists())
        page = self.client.get(reverse("platform-mind-map", args=[mind_map.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Ветки сняты с рукописного листа")
        self.assertContains(page, "Создать запись в Ганте и Канбане")
        self.assertContains(page, 'id="mind-effort"')
        self.assertContains(page, 'action: "add_url"')
        self.assertContains(page, "Переименовать")
        self.assertContains(page, "Редактировать текст")
        self.assertContains(page, "Добавить подзадачу внутрь")
        self.assertContains(page, "Добавить свободную тему")
        self.assertContains(page, "Обвести ветку рамкой")
        self.assertContains(page, "Вставить задачу-родителя")
        self.assertContains(page, 'event.key === "Delete"')
        self.assertContains(page, 'addEventListener("dblclick"')
        self.assertContains(page, "clipboardId")
        self.assertContains(page, "box.onpointerup = endDrag")
        self.assertContains(page, 'id="mind-colors"')
        self.assertContains(page, 'className = "mind-kind"')
        self.assertContains(page, 'className = "mind-body"')
        self.assertContains(page, 'addEventListener("change", saveForm)')
        self.assertContains(page, "nearestBorder")
        self.assertContains(page, '"move_link"')
        self.assertContains(page, 'id="mind-link-menu"')
        self.assertContains(page, '"style_link"')
        self.assertContains(page, '"move_edge"')
        self.assertContains(page, "mind-marquee")
        self.assertContains(page, "Скрыть связанные блоки")
        self.assertEqual(mind_map.nodes.get(title="Лист").kind, MindNode.Kind.PROJECT)
        self.assertEqual(mind_map.nodes.get(title="Кочан").kind, MindNode.Kind.TASK)
        self.assertEqual(mind_map.nodes.get(title="Сайт").kind, MindNode.Kind.SUBTASK)

    def test_node_creates_a_gantt_task(self):
        mind_map = seed_sheet(self.sub)
        node = mind_map.nodes.get(title="Сайт")
        response = self.client.post(
            reverse("platform-mind-map", args=[mind_map.pk]),
            data=json.dumps({"action": "create_task", "id": node.pk}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        task = TaskItem.objects.get(subsystem=self.sub, title="Сайт")
        self.assertTrue(node.bindings.filter(kind=MindBinding.Kind.TASK, task=task).exists())
        self.assertEqual(task.duration_days, 1)

    def test_view_only_role_cannot_add_a_branch(self):
        role = Role.objects.create(subsystem=self.sub, code="viewer", name="Просмотр")
        module = ModuleCatalog.objects.get(code="M11")
        RoleModulePermission.objects.create(role=role, module=module, can_view=True)
        user = User.objects.create_user("map_view", password="map-pass")
        SubsystemMembership.objects.create(
            user=user,
            subsystem=self.sub,
            organization=Organization.objects.get(subsystem=self.sub),
            role=role,
            is_default=True,
        )
        mind_map = seed_sheet(self.sub)
        before = MindNode.objects.filter(mind_map=mind_map).count()
        self.client.logout()
        self.client.login(username="map_view", password="map-pass")
        response = self.client.post(
            reverse("platform-mind-map", args=[mind_map.pk]),
            data=json.dumps({"action": "create", "title": "Чужая"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(MindNode.objects.filter(mind_map=mind_map).count(), before)

    def test_branch_cannot_loop_onto_itself(self):
        mind_map = seed_sheet(self.sub)
        parent = mind_map.nodes.get(title="Кочан")
        child = mind_map.nodes.get(title="Сайт")
        response = self.client.post(
            reverse("platform-mind-map", args=[mind_map.pk]),
            data=json.dumps({"action": "reparent", "id": parent.pk, "parent": child.pk}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        parent.refresh_from_db()
        self.assertNotEqual(parent.parent_id, child.pk)

    def _post(self, mind_map, payload):
        return self.client.post(
            reverse("platform-mind-map", args=[mind_map.pk]),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_subtask_checkpoint_and_link(self):
        mind_map = seed_sheet(self.sub)
        site = mind_map.nodes.get(title="Сайт")
        house = mind_map.nodes.get(title="Дом")
        created = self._post(mind_map, {"action": "create", "parent": site.pk, "kind": "subtask", "title": "Макет"})
        self.assertEqual(created.status_code, 200)
        child = mind_map.nodes.get(title="Макет")
        self.assertEqual(child.kind, MindNode.Kind.SUBTASK)
        self.assertEqual(child.parent_id, site.pk)
        moved = self._post(
            mind_map, {"action": "move_edge", "id": child.pk, "end": "target", "side": "top", "at": 0.4}
        )
        self.assertEqual(moved.status_code, 200)
        styled = self._post(
            mind_map,
            {
                "action": "style_edge",
                "id": child.pk,
                "width": 4,
                "bend": 24,
                "color": "green",
                "pattern": "solid",
                "motion": "",
                "route": "straight",
            },
        )
        self.assertEqual(styled.status_code, 200)
        child.refresh_from_db()
        self.assertEqual(child.edge_target_side, "top")
        self.assertEqual(child.edge_color, "green")
        self.assertEqual(child.edge_route, "straight")
        folded = self._post(mind_map, {"action": "update", "id": site.pk, "folded": True})
        self.assertEqual(folded.status_code, 200)
        site.refresh_from_db()
        self.assertTrue(site.folded)
        point = self._post(
            mind_map,
            {"action": "add_checkpoint", "id": site.pk, "title": "Черновик", "due_on": "2026-11-20"},
        )
        self.assertEqual(point.status_code, 200)
        checkpoint = MindCheckpoint.objects.get(node=site, title="Черновик")
        self.assertEqual(checkpoint.due_on, date(2026, 11, 20))
        self._post(mind_map, {"action": "toggle_checkpoint", "id": checkpoint.pk})
        checkpoint.refresh_from_db()
        self.assertTrue(checkpoint.done)
        linked = self._post(
            mind_map, {"action": "add_link", "source": site.pk, "target": house.pk, "kind": "depends"}
        )
        self.assertEqual(linked.status_code, 200)
        self.assertTrue(MindLink.objects.filter(source=site, target=house, kind=MindLink.Kind.DEPENDS).exists())
        link = MindLink.objects.get(source=site, target=house)
        moved = self._post(
            mind_map,
            {"action": "move_link", "id": link.pk, "end": "target", "side": "left", "at": 0.25},
        )
        self.assertEqual(moved.status_code, 200)
        link.refresh_from_db()
        self.assertEqual(link.target_side, "left")
        self.assertAlmostEqual(link.target_at, 0.25)
        refused = self._post(
            mind_map, {"action": "move_link", "id": link.pk, "end": "target", "side": "middle", "at": 0.5}
        )
        self.assertEqual(refused.status_code, 400)
        styled = self._post(
            mind_map,
            {
                "action": "style_link",
                "id": link.pk,
                "width": 4,
                "bend": 24,
                "color": "blue",
                "pattern": "solid",
                "motion": "pulse",
                "route": "elbow",
            },
        )
        self.assertEqual(styled.status_code, 200)
        link.refresh_from_db()
        self.assertEqual(link.width, 4)
        self.assertEqual(link.bend, 24)
        self.assertEqual(link.color, "blue")
        self.assertEqual(link.pattern, "solid")
        self.assertEqual(link.motion, "pulse")
        self.assertEqual(link.route, "elbow")
        bad_style = self._post(
            mind_map,
            {
                "action": "style_link",
                "id": link.pk,
                "width": 9,
                "bend": 48,
                "color": "blue",
                "pattern": "solid",
                "motion": "",
                "route": "curve",
            },
        )
        self.assertEqual(bad_style.status_code, 400)
        loop = self._post(mind_map, {"action": "add_link", "source": site.pk, "target": site.pk, "kind": "relates"})
        self.assertEqual(loop.status_code, 400)
        self._post(mind_map, {"action": "delete_link", "id": MindLink.objects.get(source=site, target=house).pk})
        self.assertFalse(MindLink.objects.filter(source=site, target=house).exists())
        self._post(mind_map, {"action": "delete_checkpoint", "id": checkpoint.pk})
        self.assertFalse(MindCheckpoint.objects.filter(pk=checkpoint.pk).exists())

    def test_dates_move_into_the_gantt_task(self):
        mind_map = seed_sheet(self.sub)
        node = mind_map.nodes.get(title="Сайт")
        updated = self._post(
            mind_map,
            {
                "action": "update",
                "id": node.pk,
                "start_on": "2026-11-01",
                "due_on": "2026-11-10",
                "progress": 100,
                "priority": 1,
            },
        )
        self.assertEqual(updated.status_code, 200)
        created = self._post(mind_map, {"action": "create_task", "id": node.pk})
        self.assertEqual(created.status_code, 200)
        task = TaskItem.objects.get(subsystem=self.sub, title="Сайт")
        self.assertEqual(task.start_date, date(2026, 11, 1))
        self.assertEqual(task.due_date, date(2026, 11, 10))
        self.assertEqual(task.duration_days, 10)
        self.assertEqual(task.kanban_column, TaskItem.KanbanColumn.DONE)
        timed = self._post(mind_map, {"action": "update", "id": node.pk, "effort_hours": 6})
        self.assertEqual(timed.status_code, 200)
        linked = self._post(
            mind_map,
            {"action": "add_url", "id": node.pk, "url": "https://github.com/example/repo", "label": "Репозиторий"},
        )
        self.assertEqual(linked.status_code, 200)
        refused = self._post(mind_map, {"action": "add_url", "id": node.pk, "url": "javascript:alert(1)"})
        self.assertEqual(refused.status_code, 400)
        task.refresh_from_db()
        self.assertEqual(task.effort_hours, 6)
        self.assertEqual(task.references.get().label, "Репозиторий")
        from django.core.files.uploadedfile import SimpleUploadedFile

        uploaded = SimpleUploadedFile("note.txt", b"hello", content_type="text/plain")
        stored = self.client.post(
            reverse("platform-mind-map", args=[mind_map.pk]),
            {"action": "add_file", "id": node.pk, "file": uploaded},
        )
        self.assertEqual(stored.status_code, 200)
        self.assertEqual(task.attachments.get().name, "note.txt")
        self.assertEqual(task.kanban_column, TaskItem.KanbanColumn.DONE)
        node.refresh_from_db()
        self.assertEqual(node.priority, 1)

    def test_project_can_be_removed(self):
        mind_map = seed_sheet(self.sub)
        response = self.client.post(
            reverse("platform-mind-map", args=[mind_map.pk]),
            {"action": "delete_project"},
        )
        self.assertRedirects(response, reverse("platform-mind-maps"))
        self.assertFalse(MindMap.objects.filter(pk=mind_map.pk).exists())

    def test_context_inserts_parent_frame_and_floating_topic(self):
        mind_map = seed_sheet(self.sub)
        site = mind_map.nodes.get(title="Сайт")
        branch = site.parent
        inserted = self._post(mind_map, {"action": "insert_parent", "id": site.pk, "title": "Над сайтом"})
        self.assertEqual(inserted.status_code, 200)
        site.refresh_from_db()
        parent = site.parent
        self.assertEqual(parent.title, "Над сайтом")
        self.assertEqual(parent.parent_id, branch.pk)
        framed = self._post(mind_map, {"action": "update", "id": branch.pk, "framed": True, "tag": "Срочно"})
        self.assertEqual(framed.status_code, 200)
        branch.refresh_from_db()
        self.assertTrue(branch.framed)
        self.assertEqual(branch.tag, "Срочно")
        floating = self._post(
            mind_map,
            {"action": "create", "kind": "task", "title": "Свободная тема", "floating": True, "x": 640, "y": 80},
        )
        self.assertEqual(floating.status_code, 200)
        free = mind_map.nodes.get(title="Свободная тема")
        self.assertTrue(free.floating)
        self.assertIsNone(free.parent_id)
        callout = self._post(
            mind_map,
            {"action": "create", "parent": site.pk, "kind": "callout", "title": "Выноска", "x": 20, "y": 20},
        )
        self.assertEqual(callout.status_code, 200)
        self.assertEqual(mind_map.nodes.get(title="Выноска").kind, MindNode.Kind.CALLOUT)

    def test_branch_moves_together_and_duplicates(self):
        mind_map = seed_sheet(self.sub)
        branch = mind_map.nodes.get(title="Кочан")
        site = mind_map.nodes.get(title="Сайт")
        moved = self._post(
            mind_map,
            {
                "action": "move_many",
                "nodes": [
                    {"id": branch.pk, "x": 400, "y": 120},
                    {"id": site.pk, "x": 640, "y": 120},
                ],
            },
        )
        self.assertEqual(moved.status_code, 200)
        branch.refresh_from_db()
        site.refresh_from_db()
        self.assertEqual((branch.x, branch.y), (400, 120))
        self.assertEqual(site.x, 640)
        copied = self._post(mind_map, {"action": "duplicate", "id": branch.pk})
        self.assertEqual(copied.status_code, 200)
        branch.refresh_from_db()
        clone = mind_map.nodes.get(title="Кочан копия")
        self.assertEqual(clone.parent_id, branch.parent_id)
        self.assertEqual((branch.x, branch.y), (400, 120))
        self.assertEqual(clone.y, branch.y)
        self.assertGreaterEqual(clone.x, site.x + 260)
        self.assertTrue(clone.children.filter(title="Сайт").exists())
        shifted = self._post(mind_map, {"action": "duplicate", "id": site.pk, "dx": 80, "dy": 40})
        self.assertEqual(shifted.status_code, 200)
        site_copy = mind_map.nodes.get(title="Сайт копия")
        self.assertEqual((site_copy.x, site_copy.y), (site.x + 80, site.y + 40))

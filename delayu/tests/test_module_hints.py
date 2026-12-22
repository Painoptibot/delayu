"""Подсказки разделов в панели справа внизу."""
from django.test import SimpleTestCase, TestCase

from delayu.data.modules_full import MODULES_FULL
from delayu.menu import MENU_SECTIONS
from delayu.module_hints import _MODULE_DETAILS, _SECTION_HINTS, get_module_hint, resolve_hint


class ModuleHintTests(TestCase):
    def test_every_catalog_module_has_own_text(self):
        missing = [row["code"] for row in MODULES_FULL if row["code"] not in _MODULE_DETAILS]
        self.assertEqual(missing, [])

    def test_license_hint_describes_customers_and_seats(self):
        hint = resolve_hint("M83", "platform-licenses")
        self.assertIn("заказчик", hint["body"].lower())
        self.assertIn("мест", hint["body"].lower())
        self.assertEqual(hint["badge"], "M83")

    def test_housing_queue_is_not_a_generic_case_hint(self):
        hint = resolve_hint("M22", "uzhv-cases")
        self.assertIn("нуждающ", hint["body"].lower())
        self.assertEqual(hint["badge"], "УЖВ")

    def test_home_has_a_hint_without_module(self):
        hint = resolve_hint("", "platform-home")
        self.assertEqual(hint["badge"], "Главная")
        self.assertTrue(hint["body"])

    def test_contour_menu_items_have_hints(self):
        missing = []
        for section in MENU_SECTIONS:
            if not section.get("template"):
                continue
            for item in section["items"]:
                if item["url_name"] not in _SECTION_HINTS:
                    missing.append(item["url_name"])
        self.assertEqual(missing, [])

    def test_catalog_description_does_not_replace_prepared_text(self):
        from delayu.models import ModuleCatalog

        ModuleCatalog.objects.update_or_create(
            code="M83",
            defaults={
                "name": "Лицензирование",
                "group": ModuleCatalog.Group.UX,
                "description": "Короткое описание из каталога",
            },
        )
        hint = get_module_hint("M83")
        self.assertNotIn("Короткое описание из каталога", hint["body"])
        self.assertIn("заказчик", hint["body"].lower())


class ModuleHintPopupTests(SimpleTestCase):
    def test_module_hint_markup_is_a_corner_popup(self):
        from pathlib import Path

        from django.conf import settings
        from django.template.loader import render_to_string

        html = render_to_string(
            "partials/module_hint_toast.html",
            {
                "module_hint": {
                    "title": "Реестр",
                    "body": "Карточки объектов.",
                    "tips": ["История версий"],
                },
                "module_hint_code": "P01",
            },
        )
        self.assertIn('id="delayuModuleHint"', html)
        self.assertIn("delayu-module-hint__header", html)
        self.assertNotIn("delayu-hint-banner", html)
        self.assertNotIn("<details", html)

        visual = Path(settings.BASE_DIR) / "src" / "assets" / "css" / "delayu-visual.css"
        css = visual.read_text(encoding="utf-8")
        self.assertNotIn(".delayu-hint-banner.delayu-module-hint", css)

        customizer = Path(settings.BASE_DIR) / "src" / "assets" / "js" / "delayu-customizer-hints.js"
        script = customizer.read_text(encoding="utf-8")
        self.assertIn("delayuModuleHintsEnabled:v5", script)
        self.assertNotIn("delayuModuleHintsEnabled'", script)

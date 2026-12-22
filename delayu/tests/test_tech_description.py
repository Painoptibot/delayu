"""Страница технического описания содержит каталог функций."""
from django.test import Client, TestCase
from django.urls import reverse

from delayu.services.system_description import build_system_description


class TechDescriptionTests(TestCase):
    def test_catalog_covers_platform_and_contours(self):
        description = build_system_description()
        codes = {
            module["code"]
            for group in description["groups"]
            for module in group["modules"]
        }
        self.assertGreaterEqual(len(codes), 90)
        for code in ("M01", "M22", "M83", "U01", "U02", "U03", "I01", "I02", "F01", "F02"):
            self.assertIn(code, codes)
        titles = [section["title"] for section in description["menu"]]
        self.assertIn("АИС УЖВ", titles)
        self.assertIn("Инвестконтур", titles)
        self.assertIn("Топливный пропуск", titles)

    def test_page_lists_functions_without_login(self):
        client = Client(HTTP_HOST="127.0.0.1")
        response = client.get(reverse("platform-tech-description"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Техническое описание", body)
        self.assertIn("Учёт жилищных вопросов", body)
        self.assertIn("Инвестконтур", body)
        self.assertIn("Топливный пропуск", body)
        self.assertIn("Лицензия", body)
        self.assertIn("Проверка файлов", body)
        self.assertIn("Второй фактор", body)
        self.assertIn("M83", body)

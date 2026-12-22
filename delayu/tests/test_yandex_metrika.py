from django.test import SimpleTestCase, override_settings
from django.template.loader import render_to_string


class YandexMetrikaTemplateTests(SimpleTestCase):
    @override_settings(YANDEX_METRIKA_ID="115280431")
    def test_counter_records_visits_and_webvisor(self):
        html = render_to_string("partials/yandex_metrika.html", {"yandex_metrika_id": "115280431"})
        self.assertIn("https://mc.yandex.ru/metrika/tag.js?id=115280431", html)
        self.assertIn("webvisor:true", html)
        self.assertIn("clickmap:true", html)
        self.assertIn("accurateTrackBounce:true", html)
        self.assertIn("trackLinks:true", html)
        self.assertIn("https://mc.yandex.ru/watch/115280431", html)

    def test_counter_is_absent_without_id(self):
        html = render_to_string("partials/yandex_metrika.html", {"yandex_metrika_id": ""})
        self.assertNotIn("mc.yandex.ru", html)

"""Пятнадцать улучшений: граница, файл, КЭП, регламент, данные, установка, журнал, ПДн, API, 2FA, поиск, житель."""
import hashlib
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from delayu.models import (
    ApiCallLog,
    AuditLog,
    CaseFile,
    CustomerLicense,
    DocumentFile,
    Favorite,
    ModuleCatalog,
    Notification,
    Organization,
    Role,
    RoleModulePermission,
    SignaturePolicy,
    SignatureRequest,
    Subsystem,
    SubsystemMembership,
    SubsystemModule,
    TaskItem,
)
from delayu.models_invest import InvestProject
from delayu.services.access import user_can
from delayu.services.contour_data import export_contour_data
from delayu.services.contour_install import install_contour
from delayu.services.contour_schedule import run_for_subsystem
from delayu.services.exploitation import collect_health_metrics, scan_uploaded_bytes
from delayu.services.integrations import create_api_key
from delayu.services.kep_adapter import KepProviderError
from delayu.services.licenses import assign_seat, issue_license
from delayu.services.object_registry import global_search
from delayu.services.privacy import mask_export_table
from delayu.services.security_policy import requires_2fa, two_factor_enforced
from delayu.services.signatures import complete_signature, create_signature_request, send_to_signing
from delayu.views_comms import CaseCommentView
from delayu.views_workplace import FavoriteDeleteView

User = get_user_model()


class NextImprovementsTests(TestCase):
    def setUp(self):
        self.sub = Subsystem.objects.create(code="home", name="Свой", status="active", industry_template="invest")
        self.other = Subsystem.objects.create(code="other", name="Чужой", status="active")
        self.org = Organization.objects.create(subsystem=self.sub, code="org", name="Орг")
        self.other_org = Organization.objects.create(subsystem=self.other, code="org", name="Чужая")
        self.role = Role.objects.create(subsystem=self.sub, code="clerk", name="Делопроизводитель")
        self.user = User.objects.create_user("clerk", password="x")
        self.admin = User.objects.create_superuser("root", "root@delayu.local", "x")
        SubsystemMembership.objects.create(
            user=self.user, subsystem=self.sub, organization=self.org, role=self.role, is_default=True
        )
        SubsystemMembership.objects.create(
            user=self.admin, subsystem=self.sub, organization=self.org, role=self.role, is_default=True
        )
        for code, action in (("M38", "can_create"), ("M13", "can_delete"), ("M05", "can_view"), ("M01", "can_view")):
            module, _ = ModuleCatalog.objects.get_or_create(code=code, defaults={"name": code, "group": "core"})
            SubsystemModule.objects.get_or_create(subsystem=self.sub, module=module, defaults={"enabled": True})
            RoleModulePermission.objects.get_or_create(
                role=self.role, module=module, defaults={"can_view": True, action: True}
            )

    def _case(self, subsystem, org, number):
        return CaseFile.objects.create(
            subsystem=subsystem, organization=org, number=number, title=number, created_by=self.admin
        )

    def test_foreign_comment_and_favorite_are_hidden(self):
        foreign = self._case(self.other, self.other_org, "FOREIGN")
        request = RequestFactory().post("/cases/1/comment/", {"body": "чужое"})
        request.user = self.user
        with self.assertRaises(Http404):
            CaseCommentView.as_view()(request, pk=foreign.pk)
        fav = Favorite.objects.create(
            user=self.user, subsystem=self.other, label="чужое", url_path="/cases/1/"
        )
        request = RequestFactory().post("/favorites/1/delete/")
        request.user = self.user
        with self.assertRaises(Http404):
            FavoriteDeleteView.as_view()(request, pk=fav.pk)

    def test_scanner_does_not_pretend_and_catches_eicar(self):
        skipped = scan_uploaded_bytes(subsystem=self.sub, filename="a.txt", content=b"hello")
        self.assertEqual(skipped.status, "error")
        self.assertEqual(skipped.threat_name, "scanner-not-configured")
        with override_settings(DELAYU_AV_SCANNER="builtin"):
            clean = scan_uploaded_bytes(subsystem=self.sub, filename="b.txt", content=b"hello")
            infected = scan_uploaded_bytes(
                subsystem=self.sub,
                filename="c.txt",
                content=b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*",
            )
        self.assertEqual(clean.status, "clean")
        self.assertEqual(infected.status, "infected")

    def test_infected_file_is_not_downloaded(self):
        upload = SimpleUploadedFile("note.txt", b"hello")
        doc = DocumentFile.objects.create(
            subsystem=self.sub, title="Заметка", uploaded_by=self.user, file=upload, is_current=True
        )
        doc.av_scans.create(subsystem=self.sub, filename="note.txt", status="infected", threat_name="EICAR")
        client = Client(HTTP_HOST="127.0.0.1")
        client.force_login(self.user)
        response = client.get(reverse("platform-document-file", args=[doc.pk]))
        self.assertEqual(response.status_code, 403)

    def test_kep_needs_provider_and_confirmation(self):
        doc = DocumentFile.objects.create(
            subsystem=self.sub, title="Акт", uploaded_by=self.user, is_current=True
        )
        SignaturePolicy.objects.create(subsystem=self.sub, mode=SignaturePolicy.Mode.KEP)
        req = create_signature_request(document=doc, requester=self.user)
        with self.assertRaises(KepProviderError):
            send_to_signing(req)
        with override_settings(DELAYU_KEP_PROVIDER="stub", DELAYU_KEP_AUTOCONFIRM=False):
            send_to_signing(req)
            req.refresh_from_db()
            self.assertTrue(req.external_id.startswith("KEP-"))
            complete_signature(req, user=self.user)
            req.refresh_from_db()
            self.assertEqual(req.status, SignatureRequest.Status.SENT)
            self.assertFalse(doc.is_signed)
        with override_settings(DELAYU_KEP_PROVIDER="stub", DELAYU_KEP_AUTOCONFIRM=True):
            complete_signature(req, user=self.user)
        doc.refresh_from_db()
        self.assertTrue(doc.is_signed)

    def test_schedule_notifies_overdue_task_and_license(self):
        TaskItem.objects.create(
            subsystem=self.sub,
            title="Срок прошёл",
            assignee=self.user,
            due_date=date.today() - timedelta(days=1),
        )
        issue_license(
            subsystem=self.sub,
            organization=self.org,
            title="Скоро конец",
            seats=1,
            valid_from=date.today() - timedelta(days=10),
            valid_until=date.today() + timedelta(days=5),
            support_until=None,
            note="",
            modules=[],
            issued_by=self.admin,
        )
        admin_role = Role.objects.create(subsystem=self.sub, code="admin", name="Админ")
        SubsystemMembership.objects.create(
            user=self.user, subsystem=self.sub, organization=self.org, role=admin_role
        )
        summary = run_for_subsystem(self.sub)
        self.assertGreaterEqual(summary["overdue_notified"], 1)
        self.assertTrue(Notification.objects.filter(subsystem=self.sub, user=self.user).exists())

    def test_data_package_excludes_foreign_cases(self):
        self._case(self.sub, self.org, "HOME-1")
        self._case(self.other, self.other_org, "FOREIGN-1")
        package = export_contour_data(self.sub)
        numbers = [row["number"] for row in package["cases"]]
        self.assertEqual(numbers, ["HOME-1"])
        raw = dict(package)
        digest = raw.pop("sha256")
        import json

        again = hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        self.assertEqual(digest, again)

    def test_install_contour_creates_admin_seat_without_demo(self):
        result = install_contour(
            package={
                "format": "delayu-studio-package",
                "format_version": 1,
                "subsystem": {"code": "fresh", "name": "Новый заказчик", "industry_template": "generic"},
                "snapshot": {},
                "studio_draft": {},
            },
            username="fresh-admin",
            password="secret-secret",
        )
        self.assertEqual(result["license"].seats, 1)
        self.assertEqual(result["license"].seat_assignments.count(), 1)
        self.assertFalse(Subsystem.objects.filter(code="fresh", industry_template="uzhv").exists())

    def test_admin_actions_are_written_and_not_editable(self):
        lic = issue_license(
            subsystem=self.sub,
            organization=self.org,
            title="Место",
            seats=1,
            valid_from=date.today(),
            valid_until=None,
            support_until=None,
            note="",
            modules=[],
            issued_by=self.admin,
        )
        assign_seat(lic, self.user, self.admin)
        self.assertTrue(
            AuditLog.objects.filter(subsystem=self.sub, action="license.seat_assign").exists()
        )
        client = Client(HTTP_HOST="127.0.0.1")
        client.force_login(self.admin)
        response = client.get(reverse("platform-subsystem-package", args=[self.sub.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            AuditLog.objects.filter(subsystem=self.sub, action="contour.package_download").exists()
        )
        from delayu.models import AppendOnlyError

        row = AuditLog.objects.filter(action="license.seat_assign").first()
        row.action = "changed"
        with self.assertRaises(AppendOnlyError):
            row.save()

    def test_export_table_masks_personal_columns(self):
        rows = mask_export_table(
            [["ФИО", "Номер"], ["Иванов Иван", "1"]],
            allow_pii=False,
        )
        self.assertNotIn("Иванов", rows[1][0])
        self.assertEqual(rows[1][1], "1")

    def test_api_key_expiry_modules_and_call_log(self):
        key, raw = create_api_key(subsystem=self.sub, name="контур", rate_limit=20)
        key.allowed_modules = ["M22"]
        key.expires_at = timezone.now() - timedelta(minutes=1)
        key.save(update_fields=["allowed_modules", "expires_at"])
        client = Client(HTTP_HOST="127.0.0.1")
        expired = client.get("/api/v1/cases/", HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(expired.status_code, 401)
        key.expires_at = timezone.now() + timedelta(days=1)
        key.save(update_fields=["expires_at"])
        forbidden = client.get("/api/v1/cases/", HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(forbidden.status_code, 403)
        key.allowed_modules = ["M43"]
        key.save(update_fields=["allowed_modules"])
        allowed = client.get("/api/v1/cases/", HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(allowed.status_code, 200)
        self.assertTrue(ApiCallLog.objects.filter(api_key=key, path="/api/v1/cases/").exists())

    def test_privileged_role_requires_second_factor(self):
        module, _ = ModuleCatalog.objects.get_or_create(code="M83", defaults={"name": "Лицензии", "group": "ux"})
        RoleModulePermission.objects.create(role=self.role, module=module, can_view=True, can_change=True)
        self.assertTrue(requires_2fa(self.user))
        self.assertFalse(requires_2fa(self.admin))

    @override_settings(DELAYU_2FA_ENABLED=False)
    def test_stand_can_turn_second_factor_off(self):
        module, _ = ModuleCatalog.objects.get_or_create(code="M83", defaults={"name": "Лицензии", "group": "ux"})
        RoleModulePermission.objects.create(role=self.role, module=module, can_view=True, can_change=True)
        self.assertFalse(two_factor_enforced())
        self.assertFalse(requires_2fa(self.user))
        client = Client(HTTP_HOST="127.0.0.1")
        response = client.post(
            reverse("login"),
            {"email-username": "clerk", "password": "x", "next": "/"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("/auth/2fa/", response["Location"])
        home = client.get("/")
        self.assertNotEqual(home.status_code, 302)
        self.assertNotIn("/auth/2fa/", home.get("Location", ""))

    def test_health_names_the_problem(self):
        metrics = collect_health_metrics(self.sub)
        self.assertIn(metrics["status"], {"ok", "error"})
        self.assertNotIn("демо", metrics.get("problems", ""))
        self.assertIn("database", metrics)
        self.assertIn("files", metrics)
        self.assertIn("kep_queue", metrics)
        from delayu.services.exploitation import health_cards

        cards = {card["key"]: card for card in health_cards(metrics)}
        self.assertEqual(cards["database"]["label"], "База")
        self.assertEqual(cards["problems"]["label"], "Причина")

    def test_search_stays_inside_invest_contour(self):
        InvestProject.objects.create(
            subsystem=self.sub, organization=self.org, code="INV-1", name="Мост"
        )
        foreign_org = self.other_org
        other = Subsystem.objects.get(code="other")
        other.industry_template = "invest"
        other.save(update_fields=["industry_template"])
        InvestProject.objects.create(
            subsystem=other, organization=foreign_org, code="INV-9", name="Чужой мост"
        )
        titles = [row["title"] for row in global_search(self.sub, "мост")]
        self.assertTrue(any("INV-1" in title for title in titles))
        self.assertFalse(any("INV-9" in title for title in titles))

    def test_citizen_cannot_open_staff_modules(self):
        citizen_role = Role.objects.create(subsystem=self.sub, code="citizen", name="Житель")
        citizen = User.objects.create_user("resident", password="x")
        SubsystemMembership.objects.filter(user=citizen).delete()
        SubsystemMembership.objects.create(
            user=citizen, subsystem=self.sub, organization=self.org, role=citizen_role, is_default=True
        )
        module, _ = ModuleCatalog.objects.get_or_create(code="M01", defaults={"name": "Студия", "group": "core"})
        SubsystemModule.objects.get_or_create(subsystem=self.sub, module=module, defaults={"enabled": True})
        RoleModulePermission.objects.create(role=citizen_role, module=module, can_view=True, can_change=True)
        self.assertFalse(user_can(citizen, "M01", "view"))
        self.assertFalse(user_can(citizen, "M83", "view"))

    def test_core_routes_import_their_modules(self):
        from delayu import views_cases, views_documents, views_correspondence, views_exploitation
        from delayu.urls_platform import urlpatterns

        by_name = {}
        for item in urlpatterns:
            view_class = getattr(getattr(item, "callback", None), "view_class", None)
            if view_class and getattr(item, "name", None):
                by_name[item.name] = view_class
        self.assertIs(by_name["platform-cases"], views_cases.CaseListView)
        self.assertIs(by_name["platform-documents"], views_documents.DocumentsListView)
        self.assertIs(by_name["platform-inbox"], views_correspondence.InboxListView)
        self.assertIs(by_name["platform-backups"], views_exploitation.BackupsView)

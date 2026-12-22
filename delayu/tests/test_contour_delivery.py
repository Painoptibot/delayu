"""Допуск по лицензии, пакет контура, подпись и граница чужого дела."""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from delayu.models import (
    BPMInstance,
    BPMTask,
    BPMTemplate,
    CaseFile,
    CustomerLicense,
    DocumentFile,
    LicenseSeat,
    ModuleCatalog,
    Organization,
    Role,
    RoleModulePermission,
    SignaturePolicy,
    Subsystem,
    SubsystemMembership,
    SubsystemModule,
)
from delayu.services.contour_acceptance import acceptance_checks
from delayu.services.documents import sign_document
from delayu.services.exploitation import restore_contour_backup, run_demo_backup
from delayu.services.licenses import assign_seat, issue_license, license_allows, support_ended_notice

User = get_user_model()


class ContourDeliveryTests(TestCase):
    def setUp(self):
        self.sub = Subsystem.objects.create(code="contour", name="Контур", status="active")
        self.other = Subsystem.objects.create(code="foreign", name="Чужой", status="active")
        self.org = Organization.objects.create(subsystem=self.sub, code="org", name="Заказчик")
        self.role = Role.objects.create(subsystem=self.sub, code="clerk", name="Делопроизводитель")
        self.module = ModuleCatalog.objects.create(code="M22", name="Дела")
        SubsystemModule.objects.create(subsystem=self.sub, module=self.module, enabled=True)
        RoleModulePermission.objects.create(role=self.role, module=self.module, can_view=True)
        self.user = User.objects.create_user(username="clerk", password="x")
        self.admin = User.objects.create_superuser(username="root", password="x", email="root@delayu.local")
        SubsystemMembership.objects.create(
            user=self.user, subsystem=self.sub, organization=self.org, role=self.role, is_default=True
        )
        SubsystemMembership.objects.create(
            user=self.admin, subsystem=self.sub, organization=self.org, role=self.role, is_default=True
        )

    def test_acceptance_checks_pass(self):
        failed = [row["name"] for row in acceptance_checks() if not row["ok"]]
        self.assertEqual(failed, [])

    def test_license_open_until_first_seat(self):
        membership = SubsystemMembership.objects.get(user=self.user)
        self.assertTrue(license_allows(membership, "M22"))
        issue_license(
            subsystem=self.sub,
            organization=self.org,
            title="Платформа",
            seats=2,
            valid_from=date.today(),
            valid_until=date.today() + timedelta(days=30),
            support_until=date.today() + timedelta(days=30),
            note="",
            modules=[],
            issued_by=self.admin,
        )
        self.assertTrue(license_allows(membership, "M22"))

    def test_license_blocks_user_without_seat(self):
        lic = issue_license(
            subsystem=self.sub,
            organization=self.org,
            title="Платформа",
            seats=1,
            valid_from=date.today(),
            valid_until=None,
            support_until=None,
            note="",
            modules=[],
            issued_by=self.admin,
        )
        seated = User.objects.create_user(username="seated", password="x")
        SubsystemMembership.objects.create(
            user=seated, subsystem=self.sub, organization=self.org, role=self.role
        )
        assign_seat(lic, seated, assigned_by=self.admin)
        membership = SubsystemMembership.objects.get(user=self.user)
        self.assertTrue(LicenseSeat.objects.filter(license__subsystem=self.sub).exists())
        self.assertFalse(license_allows(membership, "M22"))
        self.assertTrue(license_allows(membership, "M83"))

    def test_revoked_license_does_not_admit(self):
        lic = issue_license(
            subsystem=self.sub,
            organization=self.org,
            title="Платформа",
            seats=1,
            valid_from=date.today(),
            valid_until=None,
            support_until=None,
            note="",
            modules=[],
            issued_by=self.admin,
        )
        assign_seat(lic, self.user, assigned_by=self.admin)
        lic.status = CustomerLicense.Status.REVOKED
        lic.save(update_fields=["status"])
        membership = SubsystemMembership.objects.get(user=self.user)
        self.assertFalse(license_allows(membership, "M22"))

    def test_package_is_config_not_cases(self):
        CaseFile.objects.create(
            subsystem=self.sub, organization=self.org, number="C-1", title="Дело", created_by=self.admin
        )
        client = Client(HTTP_HOST="127.0.0.1")
        client.force_login(self.admin)
        response = client.get(reverse("platform-subsystem-package", args=[self.sub.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("delayu-studio-package", body)
        self.assertIn("contour-config", body)
        self.assertNotIn("C-1", body)

    def test_backup_restores_into_draft(self):
        record = run_demo_backup(self.sub, "перед сдачей")
        self.assertTrue(record.snapshot)
        self.assertIn("delayu-studio-package", record.snapshot["format"])
        message = restore_contour_backup(record)
        self.assertIn("черновик", message)

    def test_unconfigured_signature_refuses(self):
        doc = DocumentFile.objects.create(
            subsystem=self.sub, title="Акт", uploaded_by=self.user, is_current=True
        )
        with self.assertRaises(ValueError):
            sign_document(doc, self.user)
        SignaturePolicy.objects.filter(subsystem=self.sub).update(mode=SignaturePolicy.Mode.LOCAL)
        sign_document(doc, self.user)
        doc.refresh_from_db()
        self.assertFalse(doc.signature_meta.get("demo"))
        self.assertEqual(doc.signature_meta.get("method"), "local")

    def test_foreign_bpm_task_is_hidden(self):
        foreign_org = Organization.objects.create(subsystem=self.other, code="f", name="Чужой заказчик")
        foreign_role = Role.objects.create(subsystem=self.other, code="clerk", name="Делопроизводитель")
        SubsystemMembership.objects.create(
            user=self.user, subsystem=self.other, organization=foreign_org, role=foreign_role
        )
        case = CaseFile.objects.create(
            subsystem=self.other,
            organization=foreign_org,
            number="F-1",
            title="Чужое",
            created_by=self.admin,
        )
        template = BPMTemplate.objects.create(
            subsystem=self.other, code="apr", name="Согласование", steps=[]
        )
        instance = BPMInstance.objects.create(template=template, case=case)
        task = BPMTask.objects.create(
            instance=instance, step_id="1", step_name="Согласовать", assignee=self.user
        )
        module = ModuleCatalog.objects.create(code="M34", name="Согласование")
        SubsystemModule.objects.create(subsystem=self.sub, module=module, enabled=True)
        RoleModulePermission.objects.create(
            role=self.role, module=module, can_view=True, can_approve=True
        )
        from django.http import Http404
        from django.test import RequestFactory

        from delayu.views_bpm import CaseBpmDecisionView

        request = RequestFactory().post("/bpm/tasks/1/decide/", {"decision": "approve"})
        request.user = self.user
        with self.assertRaises(Http404):
            CaseBpmDecisionView.as_view()(request, pk=task.pk)
        task.refresh_from_db()
        self.assertEqual(task.status, BPMTask.Status.PENDING)

    def test_support_banner_starts_the_day_after_support_ends(self):
        membership = SubsystemMembership.objects.get(user=self.user)
        lic = issue_license(
            subsystem=self.sub,
            organization=self.org,
            title="Платформа",
            seats=1,
            valid_from=date.today() - timedelta(days=10),
            valid_until=None,
            support_until=date.today(),
            note="",
            modules=[],
            issued_by=self.admin,
        )
        self.assertIsNone(support_ended_notice(membership, today=date.today()))
        notice = support_ended_notice(membership, today=date.today() + timedelta(days=1))
        self.assertEqual(notice["number"], lic.number)
        self.assertEqual(notice["until"], date.today())

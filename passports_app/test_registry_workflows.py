from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils.datastructures import MultiValueDict

from projects_app.models import Project, ProjectRevision

from .forms import PassportUploadForm
from .models import Passport


class RegistryWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create(
            username="registry", email="registry@example.org", is_staff=True, is_superuser=True,
        )
        cls.viewer = get_user_model().objects.create(username="reader", email="reader@example.org")
        cls.passport = Passport.objects.create(
            uploaded_by=cls.admin, file="demo.pdf", document_name="Certificate",
            document_number="K-01", document_date=date(2026, 9, 3), needs_review=True,
        )
        cls.project = Project.objects.create(full_code="K-39")

    def setUp(self):
        self.client.force_login(self.admin)
        self.cleanup = reverse("passports:delete_all_passports")
        self.registry = reverse("passports:passports_list")

    def test_only_superusers_can_preview_or_confirm(self):
        self.client.force_login(self.viewer)
        for url in (self.cleanup, reverse("projects:delete_all_projects")):
            self.assertEqual(self.client.get(url).status_code, 302)
            self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(self.client.get(self.registry, {"draw": 1}).status_code, 403)

    def test_no_deletion_by_legacy_post_or_wrong_name(self):
        self.client.post(self.cleanup)
        token = self.client.get(self.cleanup).context["snapshot"]
        self.client.post(self.cleanup, {"confirmation": "Проекты", "snapshot": token})
        self.assertEqual(Passport.objects.count(), 1)

    def test_replaced_record_requires_new_confirmation_even_when_count_matches(self):
        token = self.client.get(self.cleanup).context["snapshot"]
        Passport.objects.all().delete()
        Passport.objects.create(uploaded_by=self.admin, file="other.pdf", document_name="Other")
        response = self.client.post(self.cleanup, {"snapshot": token, "confirmation": "Паспорта"})
        self.assertTrue(response.context["error"])
        self.assertEqual(Passport.objects.count(), 1)

    def test_project_cleanup_rechecks_revisions_and_cascades(self):
        url = reverse("projects:delete_all_projects")
        token = self.client.get(url).context["snapshot"]
        ProjectRevision.objects.create(project=self.project, file_name="test", file_path="test")
        changed = self.client.post(url, {"snapshot": token, "confirmation": "Проекты"})
        self.assertTrue(changed.context["error"])
        self.assertEqual(changed.context["revision_count"], 1)
        result = self.client.post(url, {"snapshot": changed.context["snapshot"], "confirmation": "Проекты"})
        self.assertEqual(result.status_code, 302)
        self.assertFalse(Project.objects.exists())
        self.assertFalse(ProjectRevision.objects.exists())
        self.assertTrue(Passport.objects.exists())

    def test_confirmed_passport_cleanup(self):
        token = self.client.get(self.cleanup).context["snapshot"]
        response = self.client.post(self.cleanup, {"snapshot": token, "confirmation": "Паспорта"})
        self.assertRedirects(response, self.registry, fetch_redirect_response=False)
        self.assertFalse(Passport.objects.exists())

    def test_registry_pagination_search_and_review(self):
        Passport.objects.create(uploaded_by=self.admin, file="other.pdf", document_name="Other",
                                document_number="K-02", document_date_text="Июль 2026")

        def rows(**params):
            return self.client.get(self.registry, {"draw": "3", **params}).json()

        page = rows(start=1, length=1, **{"order[0][column]": 2, "order[0][dir]": "asc"})
        self.assertEqual(page["recordsTotal"], 2)
        self.assertEqual([r["number"] for r in page["data"]], ["K-02"])
        self.assertEqual(rows(needs_review=1)["recordsTotal"], 1)
        for term in ("03.09.2026", "Июль", "K-02", "certificate"):
            self.assertEqual(rows(**{"search[value]": term})["recordsFiltered"], 1)
        self.assertEqual(rows(**{"search[value]": "absent"})["data"], [])

    def test_transfer_preserves_order_dates_and_sheet_count_without_saving(self):
        from acts_app.models import Act

        another = Passport.objects.create(uploaded_by=self.admin, file="next.pdf", document_name="Next",
                                          sheets_count=3, document_date_text="Июль 2026")
        response = self.client.post(reverse("acts_app:act_create"), {
            "registry_passport": [another.pk, self.passport.pk],
        })
        self.assertEqual(response.status_code, 200)
        forms = response.context["material_formset"].forms
        self.assertEqual([f["passport"].value() for f in forms], [another.pk, self.passport.pk])
        self.assertEqual(forms[0]["manual_doc_date_text"].value(), "Июль 2026")
        self.assertEqual(forms[0]["sheets_count"].value(), 3)
        self.assertFalse(Act.objects.exists())

    def test_transfer_rejects_missing_or_duplicate_passports(self):
        for ids in ([self.passport.pk, self.passport.pk], [self.passport.pk, 99999]):
            result = self.client.post(reverse("acts_app:act_create"), {"registry_passport": ids})
            self.assertRedirects(result, self.registry, fetch_redirect_response=False)

    def test_multiple_file_request_is_rejected(self):
        files = MultiValueDict({"file": [
            SimpleUploadedFile("first.pdf", b"one"), SimpleUploadedFile("second.pdf", b"two"),
        ]})
        form = PassportUploadForm({}, files)
        self.assertIn("file", form.errors)

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from acts_app.models import Act, ActStatus
from approvals_app.models import Approval
from documents_app.models import DocumentBatch, DocumentBatchProject, DocumentBatchProjectReviewStatus
from passports_app.models import Passport
from projects_app.models import Project
from transport_app.models import TransportRequest

from .dashboard import workspace_data


class WorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = get_user_model().objects.create(username="reader", email="reader@example.org")
        cls.admin = get_user_model().objects.create(
            username="admin", email="admin@example.org", is_staff=True, is_superuser=True,
        )
        cls.draft = Act.objects.create(number="AO-33", act_date=date(2026, 8, 2),
                                       status=ActStatus.DRAFT, created_by=cls.reader)
        Act.objects.create(number="AO-34", act_date=date(2026, 8, 3),
                           status=ActStatus.DRAFT, created_by=cls.admin)
        Passport.objects.create(uploaded_by=cls.admin, file="demo.pdf", document_name="Certificate",
                                document_number="PK-444", needs_review=True)
        Approval.objects.create(status=Approval.Status.PENDING)
        Approval.objects.create(status=Approval.Status.DONE)

    def home(self, *permissions):
        for permission in permissions:
            app, code = permission.split(".")
            self.reader.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))
        self.client.force_login(self.reader)
        return self.client.get(reverse("authapp:home"))

    def test_approval_search_keeps_special_characters_and_labels_dialog(self):
        self.client.force_login(self.admin)
        for route, status in (("pending", Approval.Status.PENDING), ("done", Approval.Status.DONE)):
            with self.subTest(route=route):
                url = reverse("approvals:" + route)
                Approval.objects.bulk_create([
                    Approval(status=status, description="A&B") for _ in range(26)
                ])
                response = self.client.get(url, {"q": "A&B"})
                self.assertContains(response, "q=A%26B")
                self.assertContains(response, 'aria-labelledby="addApprovalModalLabel"')
                self.assertContains(response, 'id="addApprovalModalLabel"', count=1)
                empty = self.client.get(url, {"q": "no-matches"})
                self.assertContains(empty, "Ничего не найдено")
                self.assertNotContains(empty, "<table")

    def test_transport_search_and_empty_result(self):
        self.client.force_login(self.admin)
        url = reverse("transport:list")
        self.assertContains(self.client.get(url), "Заявок пока нет")
        TransportRequest.objects.create(created_by=self.admin, place="Site 421")
        result = self.client.get(url, {"q": "421"})
        self.assertContains(result, "Site 421")
        self.assertContains(result, "Сброс")
        empty = self.client.get(url, {"q": "no-matches"})
        self.assertContains(empty, "По вашему запросу заявки не найдены")
        self.assertNotContains(empty, "<table")

    def test_anonymous_redirect_and_empty_workspace(self):
        self.assertEqual(self.client.get(reverse("authapp:home")).status_code, 302)
        response = self.home()
        self.assertEqual(response.context["queues"], [])
        self.assertEqual(response.context["recent"], [])
        self.assertNotContains(response, "PK-444")
        self.assertNotContains(response, "AO-33")
        self.assertNotContains(response, reverse("admin:index"))
        self.assertContains(response, reverse("authapp:profile"), count=1)

    def test_add_only_routes_do_not_require_list_permissions(self):
        response = self.home("documents_app.add_documentbatch", "acts_app.add_act")
        self.assertContains(response, reverse("documents:id_handover_master"))
        self.assertContains(response, reverse("acts_app:act_create"))
        self.assertNotContains(response, reverse("documents:id_handover_batch_list"))
        self.assertNotContains(response, f'href="{reverse("acts_app:act_list")}"')
        self.assertEqual(response.context["recent"], [])

    def test_passport_queue_uses_actual_list_access(self):
        response = self.home("passports_app.view_passport")
        self.assertContains(response, "PK-444")
        self.assertNotContains(response, "AO-33")
        self.assertEqual(len(response.context["queues"]), 1)
        queue = response.context["queues"][0]
        self.assertEqual(queue["count"], 1)
        self.assertTrue(self.client.get(queue["url"]).context["needs_review_filter_on"])

    def test_my_drafts_and_global_count_are_distinct(self):
        response = self.home("acts_app.view_act")
        self.assertEqual(response.context["queues"][0]["count"], 2)
        self.assertEqual(response.context["drafts"], [self.draft])
        self.assertContains(response, reverse("acts_app:act_detail", args=[self.draft.uuid]))
        self.assertNotContains(response, reverse("acts_app:act_update", args=[self.draft.uuid]))
        self.assertNotContains(response, reverse("acts_app:act_create"))

    def test_counts_match_pending_and_unstarted_only(self):
        for i, status in enumerate(DocumentBatchProjectReviewStatus.values):
            batch = DocumentBatch.objects.create(created_by=self.admin)
            DocumentBatchProject.objects.create(batch=batch, project=Project.objects.create(full_code=str(i)),
                                                order=1, review_status=status)
        DocumentBatch.objects.create(created_by=self.admin)
        response = self.home("documents_app.view_documentbatch", "approvals_app.view_approvals_pending_page")
        self.assertEqual([q["count"] for q in response.context["queues"]], [1, 2])
        self.assertNotContains(response, reverse("documents:id_handover_master"))
        self.assertNotContains(response, "PK-444")

    def test_workspace_queries_are_bounded(self):
        for index in range(10):
            Passport.objects.create(uploaded_by=self.admin, file="demo.pdf", document_name=str(index))
        with self.assertNumQueries(8):
            data = workspace_data(self.admin)
        self.assertEqual(len(data["recent"]), 7)
        dates = [item["created"] for item in data["recent"]]
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_acts_namespace_and_administration(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("acts_app:act_create"))
        self.assertContains(response, f'href="{reverse("acts_app:act_create")}" aria-current="page"')
        self.assertContains(response, reverse("passports:delete_all_passports"))
        self.assertNotContains(response, 'placeholder="Search"')

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase
from django.urls import reverse

from acts_app.models import Act, ActAttachment, Aook, AookProtocolItem, AttachmentType
from approvals_app.models import Approval
from directive_app.models import ActRole, Authorization, Directive
from documents_app.models import DocumentBatch, DocumentBatchProject
from orgs_app.models import Organization, Person
from passports_app.models import Material, Passport
from projects_app.models import Project, ProjectRevision

from .search import search as search_view


class SearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.url = reverse("authapp:search")
        cls.admin = get_user_model().objects.create(username="boss", email="admin@example.org", is_superuser=True)
        cls.reader = get_user_model().objects.create(username="reader", email="reader@example.org")
        today = date(2026, 12, 1)
        cls.project = Project.objects.create(full_code="ПР-В25", construction="Бетонная стена")
        for rev in ("01", "02"):
            ProjectRevision.objects.create(project=cls.project, revision=rev, is_latest=rev == "02",
                                           file_name="test.pdf", file_path="test.pdf")
        cls.act = Act.objects.create(number="АО-100", act_date=today, work_name="Укладка бетона В25")
        cls.act.projects.add(cls.project, Project.objects.create(full_code="В25-ДОП"))
        aook = Aook.objects.create(number="К-20", act_date=today, project=cls.project, work_name="Бетон В25")
        ActAttachment.objects.create(act=cls.act, type=AttachmentType.TEST_PROTOCOL, title="Прочность В25",
                                     sheets_count=1, doc_no="77.1")
        AookProtocolItem.objects.create(aook=aook, document_name="Прочность В25", document_number="77.2")
        Passport.objects.create(uploaded_by=cls.admin, file="demo.pdf", document_name="Сертификат",
                                document_number="88-02", original_name="Завод Восток.pdf",
                                material=Material.objects.create(name="Бетон В25"))
        cls.pending = Approval.objects.create(status=Approval.Status.PENDING, description="В25 на проверке")
        cls.done = Approval.objects.create(status=Approval.Status.DONE, description="В25 готово")
        org = Organization.objects.create(full_name="Бетон В25", short_name="В25", inn="1001001001",
                                          ogrn="1001001001001", address="Москва")
        directive = Directive.objects.create(number="В25", issuer_organization=org, date=today)
        for surname, name in (("Иванов", "Игорь"), ("Сидоров", "Виктор")):
            Authorization.objects.create(directive=directive, organization=org, role=ActRole.BUILDER_REP,
                                         person=Person.objects.create(first_name=name, last_name=surname),
                                         valid_from=today)
        batch = DocumentBatch.objects.create(created_by=cls.admin, title="Комплект № 42")
        DocumentBatchProject.objects.create(batch=batch, project=cls.project, order=1)

    def grant(self, *permissions):
        for permission in permissions:
            app, code = permission.split(".")
            self.reader.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))

    def search(self, query, **params):
        response = self.client.get(self.url, {"q": query, **params})
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return {group["key"]: group for group in response.json()["groups"]}

    def test_anonymous_and_no_access(self):
        self.assertEqual(self.client.get(self.url, {"q": "В25"}).status_code, 302)
        self.client.force_login(self.reader)
        self.assertEqual(self.search("В25"), {})
        self.assertEqual(self.search("В25", scope="acts"), {})

    def test_all_registries_and_unique_documents(self):
        self.client.force_login(self.admin)
        groups = self.search("в25")
        self.assertEqual(set(groups), {"acts", "aook", "projects", "passports", "directives", "organizations",
                                      "batches", "approvals", "protocols"})
        self.assertEqual(groups["acts"]["total"], 1)
        self.assertEqual(groups["directives"]["total"], 1)
        self.assertEqual(groups["projects"]["total"], 2)
        self.assertEqual(groups["protocols"]["total"], 2)
        self.assertEqual(groups["acts"]["items"][0]["url"], reverse("acts_app:act_detail", args=[self.act.uuid]))
        self.assertIn("Ревизия 02", self.search("ПР-В25")["projects"]["items"][0]["detail"])
        self.assertEqual(len({p["url"] for p in groups["protocols"]["items"]}), 2)

    def test_multiple_terms_literal_symbols_and_names(self):
        self.client.force_login(self.admin)
        self.assertIn("acts", self.search("  в25   БЕТОН "))
        self.assertIn("passports", self.search("восток 88-02"))
        self.assertIn("directives", self.search("игорь Иванов"))
        self.assertNotIn("directives", self.search("Игорь Сидоров"))
        self.assertIn("organizations", self.search("1001001001"))
        self.assertEqual(self.search(".*"), {})
        self.assertEqual(self.search("В"), {})
        self.assertEqual(self.client.get(self.url, {"q": "а" * 121}).status_code, 400)

    def test_approval_scope_and_filtered_destination(self):
        self.grant("approvals_app.view_approvals_pending_page")
        self.client.force_login(self.reader)
        results = self.search("В25")
        self.assertEqual(set(results), {"approvals"})
        self.assertEqual(results["approvals"]["total"], 1)
        result = results["approvals"]["items"][0]
        self.assertNotIn("готово", result["detail"])
        self.assertContains(self.client.get(result["url"]), "В25 на проверке")
        self.assertNotContains(self.client.get(reverse("approvals:pending"), {"item": self.done.pk}), "В25 готово")

    def test_project_list_permission_only(self):
        self.grant("projects_app.view_projects_page")
        self.client.force_login(self.reader)
        self.assertEqual(self.search("бетонная"), {})
        self.assertEqual(self.search("01"), {})
        result = self.search("В25")["projects"]
        self.assertEqual(result["total"], 1)
        url = result["items"][0]["url"]
        self.assertTrue(url.startswith(reverse("projects:projects_list")))
        self.assertContains(self.client.get(url), "ПР-В25")

    def test_pagination_and_scope(self):
        self.grant("acts_app.view_act")
        self.client.force_login(self.reader)
        for i in range(13):
            Act.objects.create(number=f"X-{i}", work_name="Бетон", act_date=date(2026, 10, 1))
        preview = self.search("бетон")["acts"]
        self.assertEqual(preview["total"], 14)
        self.assertEqual(len(preview["items"]), 3)
        first = self.search("бетон", scope="acts")["acts"]
        second = self.search("бетон", scope="acts", page=2)["acts"]
        self.assertEqual(len(first["items"]), 12)
        self.assertEqual(len(second["items"]), 2)
        self.assertFalse(second["more"])
        self.assertEqual(len({row["url"] for row in first["items"] + second["items"]}), 14)
        self.assertEqual(self.search("бетон", scope="passports"), {})

    def test_exact_number_before_prefix_and_substring(self):
        self.client.force_login(self.admin)
        for value in ("115", "115-1", "А-115"):
            Act.objects.create(number=value, act_date=date(2026, 12, 1))
        for query in ("115", "№ 115", "№115"):
            items = self.search(query, scope="acts")["acts"]["items"]
            self.assertEqual([x["title"] for x in items], ["№ 115", "№ 115-1", "№ А-115"])
        self.assertEqual(self.search("№№"), {})

    def test_scoped_search_queries_only_one_registry(self):
        request = RequestFactory().get(self.url, {"q": "В25", "scope": "acts"})
        request.user = self.admin
        with self.assertNumQueries(1):
            response = search_view(request)
        self.assertEqual(response.status_code, 200)

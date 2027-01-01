from datetime import date, timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from acts_app.models import Act, Aook
from directive_app.models import Directive
from orgs_app.models import Organization
from projects_app.models import Project, ProjectRevision


class RegistryPerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create(
            username="admin", email="registry@example.test", is_staff=True, is_superuser=True,
        )
        cls.reader = get_user_model().objects.create(username="reader", email="reader@example.test")
        org = Organization.objects.create(full_name="Бетон", short_name="Бетон", inn="1001001001", ogrn="1001001001001")
        day = date(2026, 1, 1)
        projects = Project.objects.bulk_create([
            Project(full_code=f"ПР-{i:03d}", needs_review=i % 2 == 0) for i in range(110)
        ])
        cls.last_project = projects[-1]
        ProjectRevision.objects.bulk_create([
            ProjectRevision(project=p, revision="01", file_name="test.pdf", file_path="test.pdf", is_latest=True)
            for p in projects
        ])
        ProjectRevision.objects.create(project=projects[0], revision="00", is_latest=False)
        Directive.objects.bulk_create([
            Directive(number=f"Д-{i:03d}", date=day + timedelta(days=i), issuer_organization=org)
            for i in range(110)
        ])
        acts = Act.objects.bulk_create([
            Act(number=str(i), act_date=day, act_year=2026, act_month=1, created_by=cls.admin, sheets_total=3)
            for i in range(110)
        ])
        link = Act.projects.through
        link.objects.bulk_create([link(act=a, project=p) for a, p in zip(acts, projects)])
        Aook.objects.create(number="Тест-АООК", act_date=day, project=projects[0], work_name="Колонны")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_initial_pages_are_bounded(self):
        for route in ("directive_app:directive_list", "projects:projects_list"):
            with self.subTest(route=route), CaptureQueriesContext(connection) as sql:
                response = self.client.get(reverse(route))
                self.assertEqual(len(response.context["object_list"]), 10)
                self.assertContains(response, 'data-total="110"')
                self.assertLessEqual(len(sql), 6)

    def test_projects_filter_permissions_and_page_size(self):
        url = reverse("projects:projects_list")
        data = self.client.get(url, {"draw": "1", "start": 10, "length": 10}).json()
        self.assertEqual(data["recordsTotal"], 110)
        self.assertIn("ПР-010", data["html"])
        self.assertNotIn("ПР-009", data["html"])
        filtered = self.client.get(url, {"draw": "2", "needs_review": "1", "search[value]": "пр-108"}).json()
        self.assertEqual((filtered["recordsTotal"], filtered["recordsFiltered"]), (55, 1))
        self.assertIn("ПР-108", filtered["html"])
        capped = self.client.get(url, {"draw": "3", "length": 30000}).json()
        self.assertEqual(capped["html"].count("<tr>"), 100)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(url, {"draw": 1}).status_code, 403)
        self.reader.user_permissions.add(Permission.objects.get(codename="view_projects_page"))
        restricted = self.client.get(url, {"draw": 1, "item": self.last_project.pk}).json()
        self.assertEqual(restricted["recordsTotal"], 1)
        self.assertNotIn("Открыть проект", restricted["html"])
        self.assertNotIn("Скачать PDF", restricted["html"])

    def test_directives_date_sort_search_and_actions(self):
        url = reverse("directive_app:directive_list")
        params = {"draw": 3, "order[0][column]": 2, "order[0][dir]": "asc"}
        data = self.client.get(url, params).json()
        self.assertEqual(data["draw"], 3)
        self.assertIn("01.01.2026", data["html"])
        self.assertIn("data-directive-share", data["html"])
        self.assertIn("csrfmiddlewaretoken", data["html"])
        data = self.client.get(url, {**params, "search[value]": "01.03.2026"}).json()
        self.assertEqual(data["recordsFiltered"], 1)
        self.assertIn("Д-059", data["html"])
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(url, params).status_code, 403)

    def test_only_the_selected_act_tab_is_loaded(self):
        for tab, unused in [("aosr", "acts_app_aook"), ("aook", "acts_app_act")]:
            with self.subTest(tab=tab), CaptureQueriesContext(connection) as sql:
                response = self.client.get(reverse("acts_app:act_list"), {"tab": tab, "page": 2})
                self.assertEqual(response.status_code, 200)
                self.assertFalse(any(f'FROM "{unused}"' in q["sql"] for q in sql))
                self.assertLessEqual(len(sql), 6)
                if tab == "aook":
                    self.assertContains(response, "Тест-АООК")

    def test_project_breakdown_and_excel_use_the_same_totals(self):
        url = reverse("statistics_app:dashboard")
        response = self.client.get(url, {"projects_page": 3})
        self.assertTrue(response.context["form"].remote_projects)
        self.assertEqual(response.context["project_count"], 110)
        self.assertEqual(len(response.context["projects"]), 10)
        self.assertEqual(response.context["totals"]["sheets"], 330)
        choices = self.client.get(url, {"lookup": "projects", "q": "пр-109"}).json()
        self.assertEqual(choices["results"], [{"id": self.last_project.pk, "text": "ПР-109"}])
        filtered = self.client.get(url, {"project": self.last_project.pk})
        self.assertEqual(filtered.context["totals"]["total"], 1)
        response = self.client.get(url, {"projects_page": 3, "export": "xlsx"})
        book = load_workbook(BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(book["Проекты"].max_row, 111)
        self.assertEqual(book["Акты"].max_row, 111)
        book.close()
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(url, {"lookup": "projects"}).status_code, 403)

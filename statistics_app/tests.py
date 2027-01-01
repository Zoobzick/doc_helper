from datetime import date, datetime, timezone
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from acts_app.models import Act, ActApprovalItem, ActMaterialItem, ActStatus
from approvals_app.models import Approval
from passports_app.models import Passport
from projects_app.models import Project


class StatisticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.url = reverse("statistics_app:dashboard")
        cls.admin = get_user_model().objects.create(
            username="admin", email="admin@example.test", first_name="Иван", is_staff=True, is_superuser=True,
        )
        cls.staff = get_user_model().objects.create(
            username="staff", email="staff@example.test", first_name="Иван", is_staff=True,
        )
        cls.one = Project.objects.create(full_code="PR-1")
        cls.two = Project.objects.create(full_code="PR-2")
        cls.act = Act.objects.create(
            number="=1+2", act_date=date(2026, 2, 1), work_end_date=date(2026, 1, 15),
            status=ActStatus.FINAL, created_by=cls.admin, sheets_total=7, work_name="A & B",
        )
        cls.act.projects.add(cls.one, cls.two)
        cls.draft = Act.objects.create(
            number="T-2", act_date=date(2026, 2, 1), status=ActStatus.DRAFT,
            created_by=cls.staff, sheets_total=7,
        )
        cls.draft.projects.add(cls.one)
        cls.other = Act.objects.create(number="T-3", act_date=date(2026, 3, 1), status=ActStatus.READY)
        # 00:00 1 марта, 23:59 3 марта и 23:59 28 февраля по Москве.
        for act, stamp in [
            (cls.act, "2026-02-28T21:00"), (cls.draft, "2026-03-03T20:59"), (cls.other, "2026-02-28T20:59"),
        ]:
            Act.objects.filter(pk=act.pk).update(created_at=datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc))

    def setUp(self):
        self.client.force_login(self.admin)

    def test_staff_access_and_detail_permission(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        regular = get_user_model().objects.create(username="regular", email="regular@example.test")
        self.client.force_login(regular)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.staff)
        response = self.client.get(self.url)
        self.assertEqual(response.context["totals"]["total"], 3)
        self.assertNotContains(response, str(self.act.uuid))
        self.assertNotContains(response, "Скачать Excel")
        self.assertEqual(self.client.get(self.url, {"export": "xlsx"}).status_code, 403)

    def test_totals_and_breakdowns_do_not_multiply_rows(self):
        response = self.client.get(self.url)
        totals = response.context["totals"]
        self.assertEqual([totals[k] for k in ("total", "sheets", "draft", "ready", "final")], [3, 14, 1, 1, 1])
        self.assertEqual(response.context["project_count"], 2)
        self.assertEqual(response.context["author_count"], 2)
        self.assertEqual(len({row["label"] for row in response.context["authors"]}), 3)
        for key, field in [("authors", "created_by"), ("projects", "project")]:
            for row in response.context[key]:
                filtered = self.client.get(self.url, {field: row["key"]}).context
                self.assertEqual(filtered["totals"]["total"], row["total"])
                self.assertEqual(filtered["totals"]["sheets"], row["sheets"])
        self.assertEqual(self.client.get(self.url, {"q": "PR-"}).context["totals"]["sheets"], 14)

    def test_creation_date_boundaries_and_empty_days(self):
        data = {"created_from": "2026-03-01", "created_to": "2026-03-03", "period_group": "day"}
        ctx = self.client.get(self.url, data).context
        self.assertEqual(ctx["totals"]["total"], 2)
        self.assertEqual(ctx["previous"]["total"], 1)
        self.assertEqual(ctx["previous"]["change"], 1)
        self.assertEqual([row["total"] for row in ctx["periods"]], [1, 0, 1])
        ctx = self.client.get(self.url, {**data, "period_group": "month"}).context
        self.assertEqual(len(ctx["periods"]), 1)
        self.assertEqual(ctx["periods"][0]["end"], "2026-03-03")
        self.assertEqual(ctx["periods"][0]["total"], 2)

    def test_work_month_is_independent_of_creation_date(self):
        params = dict(date_from="2026-01-31", date_to="2026-01", q="A & B", project=self.two.pk,
                      created_from="2026-03-01", created_by=self.admin.pk, status="FINAL")
        response = self.client.get(self.url, params)
        self.assertEqual(list(response.context["page"]), [self.act])
        self.assertEqual(response.context["work_months"][0]["key"], "2026-01")
        self.assertContains(response, "q=A+%26+B")

    def test_features_use_unique_acts_across_document_relations(self):
        approval = Approval.objects.create(status=Approval.Status.PENDING)
        self.act.approvals.add(approval)
        ActApprovalItem.objects.create(act=self.act, approval=approval)
        passport = Passport.objects.create(uploaded_by=self.admin, file="demo.pdf", document_name="Test",
                                           document_number="PK-1", needs_review=True)
        for pos in (1, 2):
            ActMaterialItem.objects.create(act=self.act, position=pos, manual_name="Сталь", sheets_count=1)
        ActMaterialItem.objects.create(act=self.act, position=3, passport=passport, sheets_count=1)
        ctx = self.client.get(self.url).context
        for key, _, count in ctx["features"]:
            self.assertEqual(count, 1, key)
            filtered = self.client.get(self.url, {"feature": key}).context["page"]
            self.assertEqual(list(filtered), [self.act if key in {"manual", "pending", "review"} else self.other])

    def test_invalid_filters_and_empty_results(self):
        for params in [{"project": "bad"}, {"created_from": "2026-07-01", "created_to": "2026-06-30"}]:
            self.assertTrue(self.client.get(self.url, params).context["form"].errors)
            self.assertEqual(self.client.get(self.url, {**params, "export": "xlsx"}).status_code, 400)
        self.assertContains(self.client.get(self.url, {"q": "missing"}), "Актов по этим условиям нет")

    def test_xlsx_preserves_text_filters_and_all_pages(self):
        for index in range(26):
            Act.objects.create(number=str(index), act_date=date(2026, 1, 1), work_name="A & B")
        response = self.client.get(self.url, {"q": "A & B", "page": 2, "export": "xlsx"})
        book = load_workbook(BytesIO(b"".join(response.streaming_content)))
        sheet = book["Акты"]
        self.assertEqual(sheet.max_row, 28)
        self.assertEqual(len(book.sheetnames), 6)
        cell = next(cell for cell in sheet["A"] if cell.value == "=1+2")
        self.assertEqual(cell.data_type, "s")
        self.assertEqual(sum(r[7] for r in list(sheet.values)[1:]), 7)
        for row in list(book["Динамика"].values)[1:]:
            self.assertEqual(row[2], sum(row[4:]))
        book.close()

    def test_chart_groups_extra_authors_without_losing_acts(self):
        for i in range(8):
            user = get_user_model().objects.create(username=f"test{i}", email=f"test{i}@example.test")
            Act.objects.create(number=str(i), act_date=date(2026, 4, 1), created_by=user)
        context = self.client.get(self.url).context
        series = context["chart"]["datasets"]
        self.assertEqual(series[-1]["label"], "Остальные")
        self.assertEqual(len(context["authors"]), 11)
        self.assertEqual(sum(sum(row["data"]) for row in series), 11)

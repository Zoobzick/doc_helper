from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from acts_app.models import Act
from projects_app.models import Project

from .models import Entry


class JournalTests(TestCase):
    def test_export_whole_journal_by_day(self):
        day = date(2026, 6, 20)
        Entry.objects.create(day=day, name="Армирование")
        Entry.objects.create(day=date(2026, 6, 19), name="=1+1")
        Entry.objects.create(day=day, name="Защита гидроизоляции")
        url = reverse("journals:export")
        self.assertContains(self.client.get(reverse("journals:ojr")), url)
        for order, dates in [("desc", [20, 20, None, 19]), ("asc", [19, None, 20, 20])]:
            response = self.client.get(url, {"order": order})
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachment", response["Content-Disposition"])
            sheet = load_workbook(BytesIO(b"".join(response.streaming_content))).active
            self.assertEqual([cell.value for cell in sheet[1]], ["Дата", "Наименование работ"])
            self.assertEqual([cell.value.day if cell.value else None for cell in sheet["A"][1:]], dates)
            self.assertEqual(sheet.page_setup.fitToWidth, 1)
            self.assertEqual(sheet.page_setup.fitToHeight, 0)
            self.assertTrue(sheet.print_title_rows)
            self.assertEqual(sheet["A2"].number_format, "dd.mm.yyyy")
            self.assertTrue(sheet["B2"].alignment.wrap_text)
            literal = next(cell for cell in sheet["B"] if cell.value == "=1+1")
            self.assertEqual(literal.data_type, "s")
            for date_cell, work_cell in sheet.iter_rows(min_row=2):
                if date_cell.value is None:
                    self.assertIsNone(work_cell.value)
                    self.assertFalse(date_cell.has_style or work_cell.has_style)
                else:
                    self.assertFalse(date_cell.font.bold)
                    self.assertEqual(date_cell.border.top.style, "thin")
                    self.assertIsNone(date_cell.fill.patternType)

    def test_waterproofing_independent_groups(self):
        response = self.client.post(self.add, {
            "waterproofing": "on", "name": "Гидроизоляция плиты Пм-1",
            "layer": ["first", "extra", "protection"],
            "first-name": "1-й слой гидроизоляции плиты Пм-1",
            "first-start": "2026-06-17", "first-end": "2026-06-18",
            "extra-name": "Дополнительный слой в зоне шва",
            "extra-start": "2026-06-20", "extra-end": "2026-06-20",
            "protection-name": "Защита гидроизоляции плиты Пм-1",
            "protection-start": "2026-06-20", "protection-end": "2026-06-20",
        })
        self.assertEqual(response.json()["added"], 4)
        rows = list(Entry.objects.all())
        self.assertEqual([r.day.day for r in rows], [17, 18, 20, 20])
        self.assertEqual(len({r.group for r in rows}), 3)
        self.assertEqual(rows[2].name, "Дополнительный слой в зоне шва")
        self.client.post(reverse("journals:edit", args=[rows[0].pk]), {"whole": "on", "name": "Слой 1"})
        self.assertEqual(Entry.objects.filter(name="Слой 1").count(), 2)

    def test_waterproofing_invalid_batch(self):
        data = {
            "waterproofing": "on", "first-name": "Первый слой",
            "first-start": "2026-06-17", "first-end": "2026-06-18",
            "second-name": "Второй слой", "second-start": "2026-06-20", "second-end": "2026-06-19",
        }
        for selected in ([], ["first", "second"], ["unknown"]):
            self.assertEqual(self.client.post(self.add, {**data, "layer": selected}).status_code, 400)
        self.assertFalse(Entry.objects.exists())

    def test_single_waterproofing_entry(self):
        response = self.client.post(self.add, {
            "name": "Гидроизоляция стены", "start": "2026-06-17", "end": "2026-06-17",
        })
        self.assertEqual(response.json()["added"], 1)

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username="journal", password="test")
        self.client.force_login(self.user)
        self.add = reverse("journals:add")
        self.create = reverse("acts_app:act_create")
        self.data = {
            "name": "Бетонирование плиты Пм-1", "start": "2026-06-20", "end": "2026-06-21",
            "reinforce": "on", "steel-name": "Армирование плиты Пм-1",
            "steel-start": "2026-06-17", "steel-end": "2026-06-19",
        }

    def test_journal_shows_latest_days_first(self):
        self.client.post(self.add, self.data)
        response = self.client.get(reverse("journals:ojr"))
        self.assertEqual([row["day"].day for row in response.context["entries"]], [21, 20, 19, 18, 17])

    def test_periods_and_group_scope(self):
        self.assertEqual(self.client.post(self.add, self.data).json()["added"], 5)
        rows = list(Entry.objects.all())
        self.assertEqual([r.day.day for r in rows], list(range(17, 22)))
        self.assertNotEqual(rows[0].group, rows[-1].group)
        edit = reverse("journals:edit", args=[rows[0].pk])
        self.client.post(edit, {"name": "Исправлено", "whole": "on"})
        self.assertEqual(Entry.objects.filter(name="Исправлено").count(), 3)
        self.client.post(edit, {"name": "Одна", "day": "2026-06-16"})
        self.assertEqual(Entry.objects.filter(name="Исправлено").count(), 2)
        self.assertEqual(Entry.objects.first().day.day, 16)
        self.assertContains(self.client.get(reverse("journals:ojr")), "Выбрать все найденные")

    def test_invalid_period_rolls_back(self):
        for changes in ({"steel-end": "2026-06-20"}, {"end": "2026-06-19"}, {"steel-name": ""}):
            self.assertEqual(self.client.post(self.add, {**self.data, **changes}).status_code, 400)
        self.assertFalse(Entry.objects.exists())

    def test_permission_required(self):
        self.client.force_login(get_user_model().objects.create_user(username="visitor", email="visitor@example.com"))
        self.assertEqual(self.client.get(reverse("journals:ojr")).status_code, 403)
        self.assertEqual(self.client.get(reverse("journals:export")).status_code, 403)
        self.assertEqual(self.client.post(self.add, self.data).status_code, 403)

    def test_changed_selection_and_mixed_names(self):
        self.client.post(self.add, self.data)
        ids = list(Entry.objects.values_list("pk", flat=True))
        response = self.client.post(self.create, {"journal_ids": str(ids)})
        self.assertContains(response, "Работы различаются")
        Entry.objects.first().delete()
        response = self.client.post(self.create, {"journal_source": response.context["journal_source"]})
        self.assertRedirects(response, reverse("journals:ojr"))
        self.assertFalse(Act.objects.exists())

    @patch("acts_app.views.generate_act_docx")
    @patch("acts_app.views.AppendixBuilder")
    def test_link_only_after_save(self, builder, generate):
        self.client.post(self.add, self.data)
        rows = list(Entry.objects.all())
        ids = [rows[2].pk, rows[0].pk]
        response = self.client.post(self.create, {"journal_ids": str(ids)})
        self.assertContains(response, reverse("journals:ojr") + "#from-act")
        form = response.context["form"]
        self.assertEqual(form["work_start_date"].value(), date(2026, 6, 17))
        self.assertEqual(form["work_end_date"].value(), date(2026, 6, 19))
        self.assertEqual(form["work_name"].value(), self.data["steel-name"])
        token = response.context["journal_source"]
        invalid = self.client.post(self.create, {"journal_source": token})
        self.assertEqual(invalid.context["journal_source"], token)
        self.assertFalse(Act.objects.exists())
        project = Project.objects.create(full_code="journal-test")
        result = self.client.post(self.create, {
            "journal_source": token, "projects": project.pk, "number": "1", "act_date": "2026-06-20",
            "work_name": "Уточнено", "work_start_date": "2026-06-17", "work_end_date": "2026-06-19",
            "copies_count": "3", "mat-TOTAL_FORMS": "0", "mat-INITIAL_FORMS": "0",
            "att-TOTAL_FORMS": "1", "att-INITIAL_FORMS": "0", "att-0-title": "Схема",
            "att-0-doc_no": "1", "att-0-doc_date": "2026-06-19", "att-0-sheets_count": "1",
            "att-0-original_state": "2",
        })
        self.assertEqual(result.status_code, 302)
        act = Act.objects.get()
        self.assertCountEqual(act.journal_entries.values_list("pk", flat=True), ids)
        self.client.post(reverse("journals:delete", args=[rows[0].pk]))
        act.refresh_from_db()
        self.assertEqual(act.work_name, "Уточнено")
        self.assertEqual(act.journal_entries.count(), 1)

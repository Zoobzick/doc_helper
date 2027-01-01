from contextlib import ExitStack
from importlib import import_module
from types import SimpleNamespace
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from acts_app.forms import ActForm
from acts_app.models import Act, ActStatus
from projects_app.models import Project


class ActCreationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username="creator", password="test")
        self.client.force_login(self.user)
        self.project = Project.objects.create(full_code="creation-test")
        self.url = reverse("acts_app:act_create")
        self.data = {
            "projects": str(self.project.pk), "number": "1", "act_date": "2026-10-21",
            "work_name": "Работы", "work_start_date": "2026-10-20", "work_end_date": "2026-10-21",
            "copies_count": "3", "mat-TOTAL_FORMS": "0", "mat-INITIAL_FORMS": "0",
            "att-TOTAL_FORMS": "1", "att-INITIAL_FORMS": "0", "att-0-title": "Исполнительная схема",
            "att-0-doc_no": "1", "att-0-doc_date": "2026-10-21", "att-0-sheets_count": "1",
            "att-0-original_state": "2", "recovery_token": "test-recovery-token",
        }
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name in ("AppendixBuilder", "generate_act_docx", "generate_and_save_registry_p3_docx"):
            self.stack.enter_context(patch("acts_app.views." + name))

    def test_mix_copy_before_original_and_number_reuse(self):
        data = {
            **self.data, "mat-TOTAL_FORMS": "1", "mat-0-manual_name": "Бетон",
            "mat-0-manual_doc_name": "Документ о качестве бетонной смеси заданного качества партии",
            "mat-0-manual_doc_no": "B-1048", "mat-0-manual_doc_date": "2026-10-19",
            "mat-0-concrete_volume_m3": "12", "mat-0-sheets_count": "1", "mat-0-paper_status": "copy",
        }
        search = reverse("acts_app:appendix_search")
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertContains(self.client.get(search, {"q": "B-1048"}), "Место оригинала не указано")
        data.update({"number": "2", "mat-0-paper_status": "original"})
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        response = self.client.get(search, {"q": "B-1048"})
        self.assertContains(response, "Оригинал в АОСР №2 от 21.10.2026")
        data["number"] = "3"
        self.assertContains(self.client.post(self.url, data), "Оригинал уже в АОСР №2")
        self.assertEqual(Act.objects.count(), 2)
        data["mat-0-manual_doc_date"] = "2026-10-20"
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        response = self.client.get(search, {"q": "B-1048"})
        self.assertContains(response, "Оригинал в АОСР №2", count=1)
        self.assertNotContains(response, "Оригинал в АОСР №3")

        from acts_app.forms import ActMaterialFormSet

        def change_mark(number, status):
            act = Act.objects.get(number=number)
            formset = ActMaterialFormSet({
                **data, "mat-INITIAL_FORMS": "1", "mat-0-id": act.materials.get().pk,
                "mat-0-manual_doc_date": "2026-10-19", "mat-0-paper_status": status,
            }, instance=act, prefix="mat")
            self.assertTrue(formset.is_valid(), formset.errors)
            formset.save()

        change_mark("2", "copy")
        change_mark("1", "original")
        self.assertContains(self.client.get(search, {"q": "B-1048"}), "Оригинал в АОСР №1")

    def test_new_form_is_not_draft(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["form"]["is_draft"].value())

    def test_only_concrete_sample_act_keeps_a_date_range(self):
        from .services.date_format import fmt_date_range_g

        data = {**self.data, "att-TOTAL_FORMS": "4", "att-0-doc_date_to": "2027-01-02"}
        for i, title in enumerate((
            "Акт об изготовлении контрольных образцов бетона",
            "Протокол испытаний контрольных образцов бетона",
            "Исполнительная схема",
        ), 1):
            data.update({
                f"att-{i}-title": title, f"att-{i}-doc_no": str(i + 10),
                f"att-{i}-doc_date": "2027-01-01", f"att-{i}-doc_date_to": "2027-01-02",
                f"att-{i}-sheets_count": "1", f"att-{i}-original_state": "2",
            })
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        row = Act.objects.get().attachments.get(doc_date_to__isnull=False)
        self.assertEqual(row.doc_no, "11")
        self.assertEqual(fmt_date_range_g(row.doc_date, row.doc_date_to), "01-02.01.2027г.")

    def test_sample_act_dates_are_optional_at_end_and_chronological(self):
        from .forms import ActAttachmentForm

        fields = {"title": " АКТ  об изготовлении контрольных образцов бетона ",
                  "doc_no": "42", "doc_date": "2027-01-02", "sheets_count": 1, "original_state": 2}
        self.assertTrue(ActAttachmentForm(fields).is_valid())
        form = ActAttachmentForm({**fields, "doc_date_to": "2027-01-01"})
        self.assertIn("doc_date_to", form.errors)

    def test_create_defaults_to_ready_and_acknowledges_recovery(self):
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 302)
        act = Act.objects.get()
        self.assertEqual(act.status, ActStatus.READY)
        self.assertEqual(act.attachments.count(), 1)
        self.assertEqual(list(act.projects.all()), [self.project])
        self.assertIn("?saved_form=test-recovery-token", response.url)

    def test_explicit_draft_can_be_completed(self):
        response = self.client.post(self.url, {**self.data, "is_draft": "on"})
        self.assertEqual(response.status_code, 302)
        act = Act.objects.get()
        self.assertEqual(act.status, ActStatus.DRAFT)
        form = ActForm(self.data, instance=act)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().status, ActStatus.READY)

    def test_validation_failure_keeps_data_and_does_not_acknowledge_recovery(self):
        response = self.client.post(self.url, {**self.data, "number": "", "is_draft": "on"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Act.objects.exists())
        self.assertTrue(response.context["form"]["is_draft"].value())
        self.assertEqual(response.context["form"]["work_name"].value(), "Работы")
        self.assertContains(response, 'value="test-recovery-token"')

    def test_summary_shows_hidden_errors_even_when_act_is_invalid(self):
        response = self.client.post(self.url, {
            **self.data, "number": "", "att-0-original_state": "99",
            "att-0-doc_no": "1" * 256,
        })
        self.assertContains(response, 'data-target="id_number"')
        self.assertContains(response, 'data-target="id_att-0-original_state"')
        self.assertContains(response, 'data-target="id_att-0-doc_no"')
        self.assertContains(response, "Акт — № Акта")
        self.assertContains(response, "Документы, строка 1 — Статус оригинала")
        self.assertContains(response, "Документы, строка 1 — Номер документа")
        self.assertFalse(Act.objects.exists())

    def test_list_filters_only_drafts_and_combines_search(self):
        for number, status in [("draft-1", ActStatus.DRAFT), ("draft-2", ActStatus.DRAFT), ("ready", ActStatus.READY), ("final", ActStatus.FINAL)]:
            Act.objects.create(number=number, status=status, act_date=date(2026, 10, 21), work_name="Работы")
        response = self.client.get(reverse("acts_app:act_list"), {"status": "DRAFT", "q": "draft-1"})
        self.assertEqual([act.number for act in response.context["acts"]], ["draft-1"])
        self.assertContains(response, 'id="act-drafts-filter" name="status" value="DRAFT"')
        self.assertNotContains(response, 'id="act-status-filter"')
        self.assertContains(response, 'class="act-draft-row"', count=1)
        self.assertNotContains(response, '>Черновик</span>')
        response = self.client.get(reverse("acts_app:act_list"))
        self.assertEqual(len(response.context["acts"]), 4)
        self.assertContains(response, 'class="act-draft-row"', count=2)
        self.assertContains(response, '<span class="registry-status">Черновик</span>', count=2)
        for old_status in ("READY", "FINAL"):
            response = self.client.get(reverse("acts_app:act_list"), {"status": old_status})
            self.assertEqual(len(response.context["acts"]), 4)

    def test_existing_drafts_are_migrated_without_changing_final_or_future_drafts(self):
        old = Act.objects.create(number="old", status=ActStatus.DRAFT, act_date=date(2026, 10, 21))
        final = Act.objects.create(number="final", status=ActStatus.FINAL, act_date=date(2026, 10, 21))
        migration = import_module("acts_app.migrations.0024_existing_acts_ready")
        migration.mark_existing_acts_ready(apps, SimpleNamespace(connection=connection))
        old.refresh_from_db()
        final.refresh_from_db()
        self.assertEqual(old.status, ActStatus.READY)
        self.assertEqual(final.status, ActStatus.FINAL)
        new = Act.objects.create(number="new", status=ActStatus.DRAFT, act_date=date(2026, 10, 21))
        self.assertEqual(new.status, ActStatus.DRAFT)

    def test_edit_preserves_final_status(self):
        act = Act.objects.create(number="final", status=ActStatus.FINAL, act_date=date(2026, 10, 21))
        form = ActForm(self.data, instance=act)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().status, ActStatus.FINAL)

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from acts_app.models import Act, Aook
from directive_app.models import Directive
from orgs_app.models import Organization
from passports_app.models import Passport
from projects_app.models import Project


class DocumentPreviewTests(TestCase):
    def setUp(self):
        self.reader = get_user_model().objects.create(username="reader", email="reader@example.org")
        self.reader.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_act", "view_passport", "view_directive"],
        ))
        self.client.force_login(self.reader)

    def test_read_only_acts_keep_preview_and_download(self):
        fields = dict(number="124", act_date=date(2026, 10, 20), work_name="Работы")
        act = Act.objects.create(**fields)
        aook = Aook.objects.create(project=Project.objects.create(full_code="КЖ-124"), **fields)
        for doc, route, download in [
            (act, "act_detail", "act_docx_download"),
            (aook, "aook_detail", "aook_zip_download"),
        ]:
            with self.subTest(route=route):
                response = self.client.get(reverse("acts_app:" + route, args=[doc.uuid]))
                self.assertContains(response, reverse("acts_app:" + download, args=[doc.uuid]))
                self.assertContains(response, 'id="pdfPreviewFrame"', count=1)
                self.assertContains(response, "data-preview-url")
                self.assertNotContains(response, "doc-actions doc-edit")
                self.assertNotContains(response, "actNoteModal")

    def test_passport_read_only_and_non_pdf_fallback(self):
        passport = Passport.objects.create(uploaded_by=self.reader, file="demo.pdf", file_ext="pdf")
        url = reverse("passports:passport_detail", args=[passport.pk])
        response = self.client.get(url)
        self.assertContains(response, "<fieldset disabled>")
        self.assertContains(response, "?raw=1#view=FitH")
        passport.file_ext = "jpg"
        passport.file = "demo.jpg"
        passport.save(update_fields=["file_ext", "file"])
        response = self.client.get(url)
        self.assertNotContains(response, "<iframe")
        self.assertContains(response, "Открыть файл")

    def test_directive_file_and_actions(self):
        org = Organization.objects.create(full_name="Строй", short_name="Строй", ogrn="123", inn="123")
        directive = Directive.objects.create(number="3", issuer_organization=org, date=date(2026, 5, 1))
        url = reverse("directive_app:directive_detail", args=[directive.uuid])
        self.assertNotContains(self.client.get(url), "data-preview-url")
        directive.pdf_file = "demo.pdf"
        directive.save(update_fields=["pdf_file"])
        response = self.client.get(url)
        self.assertContains(response, "data-preview-url")
        self.assertNotContains(response, "Добавить полномочие")
        self.assertNotContains(response, "Редактировать")

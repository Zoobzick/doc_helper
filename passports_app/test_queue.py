from io import BytesIO
from zipfile import ZipFile
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import Passport


class PassportQueueTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username="uploader", password="test")
        self.client.force_login(self.user)
        self.url = reverse("passports:passport_queue_item")
        self.key = str(uuid4())
        self.save = self.enterContext(patch("django.db.models.fields.files.FieldFile.save"))

    def upload(self, name, key=None, content=b"test"):
        return self.client.post(self.url, {"upload_id": key or self.key,
                                           "file": SimpleUploadedFile(name, content)})

    def test_page_has_one_picker(self):
        response = self.client.get(reverse("passports:passports_add"))
        for element in ("passportDropZone", "passport-picker", "queue-content", "passportForm"):
            self.assertContains(response, f'id="{element}"')
        self.assertNotContains(response, 'role="tab"')
        self.assertContains(response, 'multiple hidden accept=".pdf,.psd,.xlsx,.docx,.zip"')
        self.assertContains(response, "passport-queue.js")

    def test_archive_uses_queue_and_retries_without_duplicate_records(self):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("01/Труба (Паспорт №22 от 15.07.2026).pdf", b"test")
            archive.writestr("02/скан.pdf", b"test")
            archive.writestr("info.txt", b"other")
        result = self.upload("folder.ZIP", content=data.getvalue()).json()
        self.assertEqual(result["archive"], dict(total=3, imported=1, needs_review=1, skipped=1, errors=0))
        self.assertTrue(result["items"][0]["url"])
        self.assertEqual(self.upload("folder.ZIP", content=data.getvalue()).json(), result)
        self.assertEqual(Passport.objects.count(), 2)
        self.assertEqual(self.save.call_count, 2)

    def test_retry_returns_saved_result_and_keeps_filename_parser(self):
        name = "Труба (Паспорт №123%45 от 07.2026).pdf"
        first = self.upload(name).json()
        self.assertFalse(first["review"])
        self.assertEqual(self.upload(name).json(), first)
        self.assertEqual(self.upload("other.pdf").status_code, 400)
        self.save.assert_called_once()
        passport = Passport.objects.get()
        self.assertEqual(passport.document_number, "123/45")
        self.assertEqual(passport.document_date_text, "07.2026")
        self.assertEqual(first["url"], reverse("passports:passport_detail", args=[passport.pk]))

    def test_archive_retry_after_partial_import(self):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("a.pdf", b"a")
            archive.writestr("b.pdf", b"b")
        self.save.side_effect = [None, OSError("test interruption"), None]
        first = self.upload("batch.zip", content=data.getvalue()).json()
        self.assertEqual(first["archive"]["errors"], 1)
        self.assertEqual(Passport.objects.count(), 1)
        second = self.upload("batch.zip", content=data.getvalue()).json()
        self.assertEqual(second["archive"]["errors"], 0)
        self.assertEqual(second["items"][0]["url"], first["items"][0]["url"])
        self.assertEqual(Passport.objects.count(), 2)
        self.assertEqual(self.save.call_count, 3)

    def test_independent_results(self):
        self.assertTrue(self.upload("скан.pdf").json()["review"])
        for name in ("archive.zip", "image.png"):
            self.assertEqual(self.upload(name, str(uuid4())).status_code, 400)
        self.assertEqual(self.upload("file.pdf", content=b"").status_code, 400)
        self.assertEqual(self.upload("file.pdf", "invalid").status_code, 400)
        self.assertEqual(self.upload("file.docx", str(uuid4())).status_code, 200)
        self.assertEqual(Passport.objects.count(), 2)

    def test_permission_and_owner_isolation(self):
        first = self.upload("file.pdf").json()
        other = get_user_model().objects.create_user(username="other", email="other@example.org")
        self.client.force_login(other)
        self.assertEqual(self.upload("file.pdf").status_code, 403)
        other.is_superuser = True
        other.save()
        self.assertNotEqual(self.upload("file.pdf").json()["id"], first["id"])

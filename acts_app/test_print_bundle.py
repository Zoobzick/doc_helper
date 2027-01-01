from datetime import date
from io import BytesIO
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

from django.core.files.base import ContentFile
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from PyPDF2 import PdfReader, PdfWriter

from acts_app.models import Act, AttachmentType
from acts_app.services import print_bundle as bundle
from acts_app.services import registry_p3_docx_generator as registry


def pdf(*widths):
    writer = PdfWriter()
    for width in widths:
        writer.add_blank_page(width, 800)
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


class PrintViewTests(TestCase):
    @patch.object(bundle, "convert_docx_to_pdf")
    def test_post_renders_act_and_p3_with_permission(self, convert):
        user = get_user_model().objects.create_user(username="print")
        act = Act.objects.create(number="125", act_date=date(2026, 1, 1), work_end_date=date(2026, 1, 1),
                                 created_by=user, copies_count=2)
        act.attachments.create(type=AttachmentType.EXEC_SCHEME, sheets_count=1)
        for n in range(1, 6):
            act.materials.create(position=n, manual_name=f"Материал {n}", sheets_count=1)
        url = reverse("acts_app:act_print", args=[act.uuid])
        self.client.force_login(user)
        self.assertEqual(self.client.post(url).status_code, 403)
        user.is_superuser = True
        user.save()
        response = self.client.post(url)
        self.assertEqual(response.status_code, 409)
        convert.return_value.read_bytes.return_value = pdf(600)
        response = self.client.post(url, {"missing": response.json()["missing"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Print-Sheets"], "4")
        self.assertEqual([call.args[0].stem for call in convert.call_args_list], ["act", "p3"])
        self.assertEqual(len(PdfReader(BytesIO(b"".join(response.streaming_content))).pages), 8)


class PrintBundleTests(SimpleTestCase):
    def setUp(self):
        self.act = Mock(copies_count=3, number="125", act_date=date(2026, 1, 1))
        self.materials = self.act.materials.select_related.return_value.order_by
        self.materials.return_value = []
        self.items = self.act.approval_items.select_related.return_value.order_by
        self.items.return_value = []
        self.registries = self.act.attachments.order_by.return_value.filter
        self.registries.return_value.first.return_value = None

    @patch.object(bundle, "render_act_docx")
    @patch.object(bundle, "generate_registry_p3_docx_bytes", return_value=b"test")
    @patch.object(bundle, "render_registry_p8")
    @patch.object(bundle, "convert_docx_to_pdf")
    def test_order_copies_duplex_and_repeated_passport(self, convert, *_):
        sources = {"act": pdf(100, 101), "p3": pdf(200), "p8": pdf(400)}
        convert.side_effect = lambda path, folder: Obj(read_bytes=lambda: sources[path.stem])
        passport = Obj(document_number="1", file=ContentFile(pdf(300, 301, 302)))
        row = Obj(passport=passport, passport_id=1, position=1)
        self.materials.return_value = [row, row]
        self.items.return_value = [Obj(position=1, label_override="A", approval=Obj(file=ContentFile(pdf(500))))]
        self.registries.side_effect = lambda type: Mock(first=lambda: Obj(type=type))
        stream, sheets = bundle.build_print_bundle(self.act)
        result = PdfReader(stream)
        self.assertEqual(sheets, 10)
        self.assertEqual([p.mediabox.width for p in result.pages],
                         [100, 101] * 3 + [200] * 4 + [300, 301, 302, 302] + [400] * 4 + [500, 500])
        self.assertEqual(len({p.indirect_reference.idnum for p in result.pages}), 20)

    @patch.object(bundle, "render_act_docx")
    @patch.object(bundle, "convert_docx_to_pdf")
    def test_missing_requires_confirmation_and_registries_optional(self, convert, _):
        self.materials.return_value = [Obj(position=1, passport_id=None, manual_name="Бетон")]
        self.items.return_value = [Obj(position=1, label_override="A", approval=Obj(file=ContentFile(b"bad")))]
        convert.return_value.read_bytes.return_value = pdf(100)
        with self.assertRaises(bundle.MissingDocuments) as error:
            bundle.build_print_bundle(self.act)
        convert.assert_not_called()
        missing = error.exception.args[0]
        self.assertEqual(len(missing), 2)
        _, sheets = bundle.build_print_bundle(self.act, missing)
        self.assertEqual(sheets, 3)

    @patch.object(registry, "build_projects_text", return_value={})
    @patch.object(registry, "_resolve_registry_signer", return_value=Obj(organization="СМУ", position="Прораб", fio="Иванов"))
    def test_p8_template(self, *_):
        self.act.projects.all.return_value.order_by.return_value = []
        reg = Obj(doc_no="", type=AttachmentType.APPROVALS_REGISTRY, doc_date=self.act.act_date)
        items = [Obj(label_override="", approval=Obj(description=f"Письмо {n}"), sheets_count=n)
                 for n in range(1, 6)]
        doc = registry.render_registry_p8(self.act, reg, items)
        self.assertIn("П-8.125", doc._element.xml)
        self.assertNotIn("{{", doc._element.xml)
        self.assertEqual([c.text for c in doc.tables[0].rows[-1].cells], ["5", "Письмо 5", "5"])

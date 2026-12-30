from io import BytesIO
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from lxml import etree

from .models import Slinger, TransportRequest
from .services import _text


def word_text(content):
    with ZipFile(BytesIO(content)) as archive:
        return _text(etree.fromstring(archive.read("word/document.xml")))


class DispatchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="dispatch", email="dispatch@example.test", password="test")
        self.client.force_login(self.user)
        self.url = reverse("transport:create")
        self.data = {
            "organization": "Строй", "site": "Участок 5", "date": "2027-01-03", "contact": "Иванов",
            "phone": "123", "version": 1, "machines-TOTAL_FORMS": 2, "machines-INITIAL_FORMS": 0,
            "power": "no", "slinger": "Петров", "slinger_cert": "55", "slinger_date": "2026-03-10",
            "ppr": "yes", "remember": "on", "order": "12", "permit_date": "2026-12-10",
        }
        for i, (kind, vehicle, count) in enumerate([("dsm", "Длинномер", 3), ("crane", "Автокран", 1)]):
            for key, value in dict(kind=kind, vehicle=vehicle, quantity=count, start="2027-01-04",
                                   end="2027-01-31", work="Монтаж", hours="С 8 до 17").items():
                self.data[f"machines-{i}-{key}"] = value

    def create(self):
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 302)
        return TransportRequest.objects.order_by("pk")

    def download(self, name, pk):
        return b"".join(self.client.get(reverse("transport:" + name, args=[pk])).streaming_content)

    def test_batch_and_separate_templates(self):
        truck, crane = self.create()
        self.assertEqual(truck.batch, crane.batch)
        self.assertEqual(truck.items.get().quantity, 3)
        self.assertNotIn("slinger", truck.dispatch)
        text = word_text(self.download("word", truck.pk))
        self.assertIn("Количество: 3", text)
        self.assertIn("«04» января 2027", text)
        self.assertNotIn("Петров", text)
        self.assertNotIn("{{", text)
        Slinger.objects.update(certificate="99")
        text = word_text(self.download("word", crane.pk))
        for value in ["Автокран", "Петров", "№ 55", "☒ да", "☒ нет", "10» декабря 2026"]:
            self.assertIn(value, text)
        self.assertNotIn("{{", text)
        with ZipFile(BytesIO(self.download("archive", crane.pk))) as archive:
            self.assertEqual(len(archive.namelist()), 2)
        self.assertContains(self.client.get(self.url), 'value="99"')

    def test_invalid_second_position_saves_nothing(self):
        for key, val in [("end", "2027-01-01"), ("quantity", 0), ("vehicle", "")]:
            response = self.client.post(self.url, {**self.data, "machines-1-" + key: val})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(TransportRequest.objects.exists())
            self.assertFalse(Slinger.objects.exists())

    def test_edit_and_copy(self):
        truck, crane = self.create()
        url = reverse("transport:edit", args=[truck.pk])
        data = {**self.data, "machines-TOTAL_FORMS": 1, "machines-0-quantity": 4}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertContains(self.client.post(url, data), "уже изменена")
        truck.refresh_from_db()
        self.assertEqual(truck.items.get().quantity, 4)
        self.assertEqual(crane.items.get().quantity, 1)
        self.client.post(reverse("transport:copy", args=[truck.pk]), data)
        self.assertNotEqual(TransportRequest.objects.latest("pk").batch, truck.batch)

    def test_slingers_are_personal(self):
        self.create()
        row = Slinger.objects.get()
        other = get_user_model().objects.create_superuser(username="other", email="other@example.test", password="test")
        self.client.force_login(other)
        self.assertNotContains(self.client.get(self.url), "Петров")
        self.assertEqual(self.client.post(reverse("transport:forget", args=[row.pk])).status_code, 404)
        self.assertTrue(Slinger.objects.filter(pk=row.pk).exists())

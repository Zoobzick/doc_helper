from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase


class PageAssetsTests(TestCase):
    def test_page_dependencies(self):
        admin = get_user_model().objects.create(
            username="assets", email="assets@example.org", is_staff=True, is_superuser=True,
        )
        self.client.force_login(admin)
        jquery = "jquery-3.7.1.min.js"
        tables = (jquery, "jquery.dataTables.min.js", "dataTables.bootstrap5.min.js")
        select = (jquery, "select2.min.js")
        pages = {
            "/": (),
            "/statistics/": ("chart.umd.js",),
            "/projects/": (*tables, "table-width.js"),
            "/directives/": (*tables, "table-width.js"),
            "/passports/": tables,
            "/acts/create/": (*tables, "htmx.min.js"),
            "/acts/": select,
            "/approvals/pending/": select,
            "/approvals/": select,
        }
        dependencies = set().union(*pages.values())
        for path, expected in pages.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                for script in dependencies:
                    self.assertEqual(html.count("/" + script), int(script in expected), script)
                positions = [html.index("/" + script) for script in expected]
                self.assertEqual(positions, sorted(positions))
                for vendor in ("apexcharts", "echarts", "tinymce", "quill", "simple-datatables",
                               "moment", "boxicons", "remixicon", "datatables/1.13.6"):
                    self.assertNotIn("/vendor/" + vendor + "/", html)

    def test_read_only_approvals_skip_picker(self):
        reader = get_user_model().objects.create(username="viewer", email="viewer@example.org")
        reader.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="approvals_app",
            codename__in=["view_approvals_pending_page", "view_approvals_done_page"],
        ))
        self.client.force_login(reader)
        for path in ("/approvals/pending/", "/approvals/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertNotContains(response, "select2.min.")
                self.assertNotContains(response, "/vendor/jquery/")

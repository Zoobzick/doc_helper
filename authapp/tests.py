from django.test import RequestFactory, SimpleTestCase
from django.contrib.messages import ERROR, INFO
from django.contrib.messages.storage.base import Message
from django.template.loader import render_to_string

from settings import error_views


class ErrorViewsTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/missing-page/")

    def test_failed_posts_never_offer_reload(self):
        for view in (error_views.bad_request, error_views.server_error):
            response = view(RequestFactory().post("/save/"))
            self.assertNotIn(b"location.reload", response.content)
            self.assertIn("Сохранение не подтверждено", response.content.decode())
            self.assertEqual(response["Cache-Control"], "no-store")

    def test_illustrations_match_status_codes(self):
        for code in (400, 403, 404, 500):
            with self.subTest(code=code):
                html = error_views._render_error(self.request, code).content.decode()
                if code == 400:
                    self.assertNotIn("assets/img/errors/", html)
                    self.assertIn("Некорректный запрос", html)
                else:
                    self.assertIn(f"assets/img/errors/error-{code}.png", html)
        post = error_views.server_error(RequestFactory().post("/save/"))
        self.assertContains(post, 'class="doc-error-guidance">Сохранение не подтверждено', status_code=500)

    def test_read_error_can_be_retried(self):
        self.assertIn(b"location.reload", error_views.server_error(self.request).content)

    def test_csrf_failure_has_separate_recovery_instructions(self):
        response = error_views.csrf_failure(RequestFactory().post("/save/"), "secret failure details")
        self.assertContains(response, "Форма не отправлена", status_code=403)
        self.assertNotContains(response, "secret failure details", status_code=403)

    def test_error_after_three_messages_is_preserved_and_escaped(self):
        messages = [Message(INFO, str(i)) for i in range(3)] + [Message(ERROR, "Ошибка <файл>")]
        html = render_to_string("components/messages.html", {"messages": messages})
        self.assertIn("Ошибка &lt;файл&gt;", html)
        self.assertIn('data-bs-autohide="false"', html)

    def test_page_not_found_renders_humorous_404(self):
        response = error_views.page_not_found(self.request)

        self.assertEqual(response.status_code, 404)
        self.assertContains(
            response,
            "этой страницы нет даже в параллельной вселенной",
            status_code=404,
        )

    def test_permission_denied_renders_humorous_403(self):
        response = error_views.permission_denied(self.request)

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "ключи у администратора", status_code=403)

    def test_server_error_renders_humorous_500(self):
        response = error_views.server_error(self.request)

        self.assertEqual(response.status_code, 500)
        self.assertContains(
            response,
            "Сервер споткнулся и упал",
            status_code=500,
        )

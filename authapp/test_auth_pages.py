from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class AuthPagesTests(TestCase):
    def test_login_and_registration_use_shared_brand(self):
        for view, purpose in (("login", "current-password"), ("register", "new-password")):
            response = self.client.get(reverse("authapp:" + view))
            self.assertContains(response, "assets/img/dochelper-dark.svg")
            self.assertContains(response, "assets/img/dochelper-icon.svg")
            self.assertContains(response, "assets/img/dochelper-touch.png")
            self.assertContains(response, f'autocomplete="{purpose}"')
            self.assertContains(response, 'name="csrfmiddlewaretoken"')
            self.assertContains(response, 'for="id_email"')

    def test_login_remember_me(self):
        credentials = {"email": "user@example.org", "password": "login-test"}
        get_user_model().objects.create_user(username="tester", **credentials)
        for remember in (False, True):
            fields = dict(credentials)
            if remember:
                fields["remember"] = "on"
            response = self.client.post(reverse("authapp:login"), fields)
            self.assertRedirects(response, reverse("authapp:home"), fetch_redirect_response=False)
            self.assertEqual(self.client.session.get_expire_at_browser_close(), not remember)
            self.client.logout()

    def test_register_requires_approval(self):
        email = "new@example.org"
        response = self.client.post(reverse("authapp:register"), {
            "first_name": "Иван", "last_name": "Иванов", "email": email,
            "password1": "test-password", "password2": "test-password",
        }, follow=True)
        self.assertContains(response, "Ожидайте подтверждения")
        self.assertFalse(get_user_model().objects.get(email=email).is_active)

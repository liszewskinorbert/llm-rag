from django.contrib.auth import get_user_model
from django.template.loader import get_template
from django.test import TestCase
from django.urls import reverse

from site_controls.models import SiteDisplay

PUBLIC = 'id="cpu-rag-theme-public-v416"'
TOKENS = 'id="cpu-rag-theme-tokens-v416"'
ADMIN = 'id="cpu-rag-theme-admin-v416"'


class RagThemeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.reader = user.objects.create_user(username="theme-reader")
        cls.admin = user.objects.create_superuser(username="theme-admin")
        SiteDisplay.objects.filter(pk=1).update(quality_lab=True)

    def test_application_views_use_shared_theme_and_preserve_auth(self):
        for route in ("home", "documents", "history", "statistics"):
            self.assertEqual(self.client.get(reverse(route)).status_code, 302)
        self.client.force_login(self.reader)
        for route in ("home", "documents", "history", "statistics"):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertContains(response, PUBLIC, count=1)
                self.assertContains(response, TOKENS, count=1)
        self.assertEqual(self.client.get(reverse("quality_dashboard")).status_code, 404)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("quality_dashboard")), PUBLIC)

    def test_login_and_reset_views(self):
        for route in ("login", "password_reset", "password_reset_done", "password_reset_complete"):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertContains(response, PUBLIC, count=1)
                self.assertContains(response, 'content="same-origin"')
        self.assertContains(self.client.get(reverse("login")), "Nie pamiętasz hasła?")

    def test_admin_login_dashboard_forms_and_change_lists(self):
        response = self.client.get(reverse("admin:login"))
        self.assertContains(response, ADMIN, count=1)
        self.assertContains(response, "RAG / Administracja")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.client.force_login(self.admin)
        for route, args in (
            ("admin:index", []), ("admin:auth_user_changelist", []),
            ("admin:auth_user_change", [self.reader.pk]),
            ("admin:site_controls_sitedisplay_change", [1]),
            ("admin:password_change", []),
        ):
            with self.subTest(route=route):
                self.assertContains(self.client.get(reverse(route, args=args)), ADMIN, count=1)

    def test_error_pages_are_generic(self):
        expected = {"403.html":"Brak dostępu","404.html":"Nie znaleziono strony",
                    "500.html":"Coś poszło nie tak"}
        for template, text in expected.items():
            output = get_template(template).render({})
            self.assertIn(PUBLIC, output)
            self.assertIn(text, output)

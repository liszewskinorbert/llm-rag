from datetime import timedelta
import re
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.core.mail.backends.locmem import EmailBackend
from django.test import Client, TestCase, override_settings
from django.urls import reverse


class RecoveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            "tester", email="tester@example.invalid", password="old-Secret-77")
        cls.inactive = get_user_model().objects.create_user(
            "inactive", email="inactive@example.invalid", password="old-Secret-77", is_active=False)
        cls.external = get_user_model().objects.create_user(
            "external", email="external@example.invalid")

    def setUp(self):
        cache.clear()
        mail.outbox = []
        self.smtp = override_settings(RAG_RESET_MODE="smtp", RAG_PUBLIC_URL="https://rag.example.invalid",
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST="smtp.example.invalid",
            EMAIL_USE_TLS=True, EMAIL_USE_SSL=False, PASSWORD_RESET_TIMEOUT=3600)
        self.smtp.enable()
        self.addCleanup(self.smtp.disable)
        transport = patch("django.core.mail.get_connection", return_value=EmailBackend())
        transport.start()
        self.addCleanup(transport.stop)

    def send(self, email="tester@example.invalid", **meta):
        return self.client.post(reverse("password_reset"), {"email": email}, **meta)

    def link(self):
        return re.search(r"https?://[^\s]+", mail.outbox[-1].body).group()

    def test_existing_login_and_destination(self):
        login = reverse("login")
        self.assertContains(self.client.get(login), "Nie pamiętasz hasła?")
        resp = self.client.post(login, {"username":"tester","password":"old-Secret-77","next":reverse("history")})
        self.assertRedirects(resp, reverse("history"), fetch_redirect_response=False)
        self.assertEqual(self.client.post(reverse("logout")).status_code, 302)
        resp = self.client.post(login, {"username":"tester","password":"old-Secret-77","next":"https://other.invalid"})
        self.assertRedirects(resp, reverse("home"), fetch_redirect_response=False)

    def test_reset_request_and_token_single_use(self):
        self.assertRedirects(self.send(), reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        link = urlsplit(self.link())
        self.assertEqual(link.netloc, "rag.example.invalid")
        self.assertEqual(link.scheme, "https")
        confirm = self.client.get(link.path)
        self.assertEqual(confirm.status_code, 302)
        self.assertNotIn(link.path.rsplit("/", 2)[1], confirm.url)
        submission = self.client.post(confirm.url, {"new_password1":"new-Secret-81","new_password2":"new-Secret-81"})
        self.assertRedirects(submission, reverse("password_reset_complete"))
        self.assertContains(self.client.get(link.path), "Ten link wygasł")
        self.assertFalse(self.client.login(username="tester", password="old-Secret-77"))
        self.assertTrue(self.client.login(username="tester", password="new-Secret-81"))

    def test_timestamp_expiration(self):
        self.send()
        link = urlsplit(self.link())
        real_now = default_token_generator._now()
        with patch.object(default_token_generator, "_now", return_value=real_now+timedelta(hours=2)):
            self.assertContains(self.client.get(link.path), "Ten link wygasł")

    def test_same_response_for_unknown_inactive_external_and_duplicate(self):
        get_user_model().objects.create_user("dup", email="tester@example.invalid", password="old-Secret-88")
        for address in ("tester@example.invalid", "missing@example.invalid",
                        "inactive@example.invalid", "external@example.invalid"):
            self.assertRedirects(self.send(address), reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_email_limit_is_shared_across_addresses(self):
        for i in range(4):
            self.assertRedirects(self.send(REMOTE_ADDR=f"192.0.2.{i+1}"), reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 3)

    def test_csrf_required(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(strict.post(reverse("password_reset"), {"email":"tester@example.invalid"}).status_code, 403)

    @override_settings(RAG_RESET_MODE="off")
    def test_missing_configuration_does_not_send(self):
        self.assertContains(self.client.get(reverse("password_reset")), "nie jest jeszcze skonfigurowane")
        self.assertRedirects(self.send(), reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(RAG_PUBLIC_URL="http://rag.example.invalid")
    def test_smtp_requires_https_for_application(self):
        self.assertContains(self.client.get(reverse("password_reset")), "nie jest jeszcze skonfigurowane")
        self.send()
        self.assertEqual(len(mail.outbox), 0)

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .models import SiteDisplay


class MenuTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.reader = user.objects.create_user(username="reader")
        cls.staff = user.objects.create_user(username="staff", is_staff=True)
        cls.root = user.objects.create_user(username="admin-local", is_staff=True, is_superuser=True)

    def toggle(self, **fields):
        self.assertEqual(SiteDisplay.objects.filter(pk=1).update(**fields), 1)

    def ask(self):
        diagnostics = {"model": "diagnostic-only-model", "query_id": 1,
                       "usage": {"calls": 0}, "quality": {"status": "ok"}}
        src = {"number": 1, "document_id": 123, "filename": "test.txt",
               "position": 1, "excerpt": "Treść źródłowa", "score": "0.997"}
        with patch("knowledge.views.ask_with_diagnostics", return_value=("Przykładowa odpowiedź", [src], diagnostics)):
            return self.client.post(reverse("home"), {"action": "ask", "question": "Pytanie testowe"})

    def test_default_and_normal_navigation(self):
        self.client.force_login(self.reader)
        for route in ["home", "statistics", "history"]:
            self.assertContains(self.client.get(reverse(route)), 'aria-label="Menu aplikacji"')
        response = self.ask()
        self.assertContains(response, "Przykładowa odpowiedź")
        self.assertContains(response, "Treść źródłowa")
        self.assertNotContains(response, "Szczegółowe pomiary RAG")
        self.assertNotContains(response, "Kontrola cytowań i kompletności")
        self.assertNotContains(response, "Tokeny i koszty OpenAI")
        self.assertNotContains(response, "diagnostic-only-model")
        self.assertNotContains(response, "0.997")
        self.assertContains(self.client.get(reverse("statistics")), "Synchronizacja katalogów")
        self.assertNotContains(self.client.get(reverse("statistics")), "Statystyki systemu")

    def test_independent_panels(self):
        self.client.force_login(self.staff)
        markers = {"overview": "diagnostic-only-model", "timings": "Szczegółowe pomiary RAG",
                   "answer_quality": "Kontrola cytowań i kompletności", "usage": "Tokeny i koszty OpenAI"}
        for flag, text in markers.items():
            with self.subTest(flag=flag):
                self.toggle(**{field: field == flag for field in markers})
                response = self.ask()
                self.assertContains(response, text)
                for other in set(markers) - {flag}:
                    self.assertNotContains(response, markers[other])

    def test_staff_visibility_and_stats(self):
        self.toggle(usage=True, stats=True)
        self.client.force_login(self.reader)
        self.assertNotContains(self.ask(), "Tokeny i koszty OpenAI")
        self.assertNotContains(self.client.get(reverse("statistics")), "Statystyki systemu")
        self.client.force_login(self.staff)
        self.assertContains(self.ask(), "Tokeny i koszty OpenAI")
        self.assertContains(self.client.get(reverse("statistics")), "Statystyki systemu")
        self.toggle(staff_only=False)
        self.client.force_login(self.reader)
        self.assertContains(self.ask(), "Tokeny i koszty OpenAI")
        self.assertContains(self.client.get(reverse("statistics")), "Statystyki systemu")

    def test_quality_direct_urls(self):
        quality = reverse("quality_dashboard")
        add = reverse("quality_add_case")
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(quality).status_code, 404)
        self.assertEqual(self.client.post(add).status_code, 404)
        self.assertNotContains(self.client.get(reverse("home")), f'href="{quality}"')
        self.toggle(quality_lab=True, staff_only=False)
        self.assertEqual(self.client.get(quality).status_code, 404)
        self.assertEqual(self.client.post(add).status_code, 404)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(quality).status_code, 200)
        self.assertContains(self.client.get(reverse("home")), f'href="{quality}"')
        self.assertEqual(self.client.post(add).status_code, 302)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(quality).status_code, 404)
        self.assertEqual(self.client.post(add).status_code, 404)

    def test_admin_only_changes_global_settings(self):
        change = reverse("admin:site_controls_sitedisplay_change", args=[1])
        self.client.force_login(self.staff)
        from urllib.parse import urlencode
        login = reverse("admin:login") + "?" + urlencode({"next": change})
        before = SiteDisplay.objects.get(pk=1).timings
        self.assertRedirects(self.client.get(change), login, fetch_redirect_response=False)
        self.assertRedirects(self.client.post(change, {"timings": "on"}), login, fetch_redirect_response=False)
        self.assertEqual(SiteDisplay.objects.get(pk=1).timings, before)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(change).status_code, 200)
        self.assertEqual(self.client.post(change, {"timings": "on", "staff_only": "on", "_save": "Zapisz"}).status_code, 302)
        self.assertTrue(SiteDisplay.objects.get(pk=1).timings)
        self.assertContains(self.ask(), "Szczegółowe pomiary RAG")

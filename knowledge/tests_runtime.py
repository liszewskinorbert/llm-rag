"""Basic deployment checks, independent of the database running the test suite."""

import os
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.runtime import database, django_secret


class InstallationTests(SimpleTestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))

    @patch.dict(os.environ, {"DJANGO_SECRET_KEY": "use-my-existing-key"})
    def test_existing_key_never_creates_a_fallback(self):
        self.assertEqual(django_secret(self.data), "use-my-existing-key")
        self.assertFalse((self.data / "secret").exists())

    @patch.dict(os.environ, {"DJANGO_SECRET_KEY": ""})
    def test_automatic_key_persists_and_rejects_truncation(self):
        first = django_secret(self.data)
        self.assertGreaterEqual(len(first), 50)
        self.assertEqual(django_secret(self.data), first)
        self.assertNotEqual(django_secret(self.data / "second"), first)
        path = self.data / "secret" / "django.key"
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0)
        path.write_text("")
        with self.assertRaises(ImproperlyConfigured):
            django_secret(self.data)

    @patch.dict(os.environ, {"RAG_DB_ENGINE": "sqlite"})
    def test_sqlite_database_goes_in_data_directory(self):
        self.assertEqual(database(self.data)["NAME"], self.data / "db.sqlite3")

    @patch.dict(os.environ, {"RAG_DB_ENGINE": "postgresql", "POSTGRES_PASSWORD": ""})
    def test_postgres_requires_password_and_uses_configured_host(self):
        with self.assertRaises(ImproperlyConfigured):
            database(self.data)
        with patch.dict(os.environ, {"POSTGRES_HOST": "db", "POSTGRES_PASSWORD": "fake-secret"}):
            self.assertEqual(database(self.data)["HOST"], "db")
        with patch.dict(os.environ, {"RAG_DB_ENGINE": "invalid"}):
            with self.assertRaises(ImproperlyConfigured):
                database(self.data)

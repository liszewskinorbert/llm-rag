from contextlib import closing
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from .document_import import approve_batch, preview
from .models import Document, FolderSource, KnowledgeReview
from .sync import sync_folder
from .text_search import search_text


@override_settings(KQG_CLOUD_DEPARTMENTS=(), KQG_LOCAL_REVIEW=True, RAG_PDF_OCR=False)
class SourceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("operator")
        cls.reader = get_user_model().objects.create_user("reader")
        cls.it = Group.objects.get(name="IT")
        cls.hr = Group.objects.get(name="Kadry")
        cls.it.user_set.add(cls.reader)

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.home / "sources" / "it"
        self.folder.mkdir(parents=True)
        self.hr_folder = self.home / "sources" / "kadry"
        self.hr_folder.mkdir()
        self.enterContext(
            self.settings(RAG_SYNC_ROOT=str(self.home / "sources"), MEDIA_ROOT=self.home / "media")
        )
        self.source = FolderSource.objects.create(owner=self.admin, department=self.it, relative_path=".")
        self.client.force_login(self.admin)

    def test_scanning_shows_drafts_and_separates_department_folders(self):
        for root, name in [(self.folder, "Visible"), (self.hr_folder, "Private")]:
            (root / f"{name}.txt").write_text(name, encoding="utf-8")
        (self.folder / "~$temp.docx").write_bytes(b"partial")
        (self.folder / ".hidden.txt").write_text("private", encoding="utf-8")
        self.client.post(reverse("add_folder"), {"relative_path": ".", "department": self.hr.pk})
        hr_source = FolderSource.objects.get(department=self.hr)
        self.assertEqual(sync_folder(hr_source)["added"], 1)
        page = self.client.post(reverse("sync_folder_now", args=[self.source.pk]), follow=True)
        self.assertContains(page, "Visible.txt")
        self.assertNotContains(page, "Private.txt")
        self.assertEqual(page.context["folder"], self.source)
        self.assertEqual(Document.objects.count(), 2)
        self.assertEqual(sync_folder(self.source)["unchanged"], 1)
        self.assertFalse(KnowledgeReview.objects.exclude(approved_hash="").exists())
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse("documents"), {"folder": hr_source.pk}).status_code, 404)
        self.assertNotContains(self.client.get(reverse("statistics")), "Private.txt")

    def test_corrupt_sync_keeps_existing_index_and_valid_change_requires_approval(self):
        path = self.folder / "procedura.txt"
        path.write_text("Pierwszy tekst", encoding="utf-8")
        sync_folder(self.source)
        doc = Document.objects.get()
        data = preview(doc, self.admin, doc.knowledge_review)
        approve_batch(self.admin, [data["token"]], "text", [doc.pk])
        call_command("process_rag_queue", stdout=StringIO())
        doc.refresh_from_db()
        self.assertEqual(doc.status, "ready")
        self.assertEqual(sync_folder(self.source)["unchanged"], 1)
        before = doc.file.path
        path.write_bytes(b"\x00\x04")
        self.assertTrue(sync_folder(self.source)["errors"])
        doc.refresh_from_db()
        self.assertEqual(doc.file.path, before)
        self.assertEqual(doc.status, "ready")
        self.assertTrue(search_text(self.reader, "pierwszy"))
        path.write_text("Drugi tekst", encoding="utf-8")
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(sync_folder(self.source)["updated"], 1)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "review")
        self.assertEqual(doc.knowledge_review.draft, "Drugi tekst")
        self.assertFalse(doc.knowledge_review.approved_hash)
        self.assertEqual(doc.knowledge_review.history[-1]["draft"], "Pierwszy tekst")
        self.assertFalse(Path(before).exists())
        self.assertEqual(path.read_text(encoding="utf-8"), "Drugi tekst")
        self.assertEqual(self.client.get(reverse("document_edit", args=[doc.pk])).status_code, 404)

    def test_rollback_cleans_failed_copy_and_keeps_source_file(self):
        path = self.folder / "dane.txt"
        path.write_text("Źródło", encoding="utf-8")
        with (
            patch.object(KnowledgeReview, "save", side_effect=OSError("test")),
            self.assertLogs("knowledge.sync"),
        ):
            self.assertTrue(sync_folder(self.source)["errors"])
        self.assertFalse(Document.objects.exists())
        self.assertTrue(path.exists())
        self.assertFalse(any(f.is_file() for f in (self.home / "media").rglob("*")))

    def database(self):
        snapshot = self.folder / "terminy.sqlite3"
        with closing(sqlite3.connect(snapshot)) as db, db:
            db.execute("CREATE TABLE spotkania (kod TEXT, termin TEXT, prywatne TEXT, obraz BLOB)")
            db.execute(
                "INSERT INTO spotkania VALUES (?, ?, ?, ?)", ("IT-03", "Środa", "Tylko w bazie", b"raw")
            )
            db.execute("CREATE VIEW podglad AS SELECT * FROM spotkania")
        return snapshot

    def import_table(self, **options):
        output = StringIO()
        data = {
            "database": "terminy.sqlite3",
            "table": "spotkania",
            "user": self.admin.username,
            "columns": ["kod", "termin"],
            "department": "IT",
            "stdout": output,
        }
        call_command("import_rag_table", **{**data, **options})
        return output.getvalue()

    def test_sqlite_snapshot_is_read_only_scoped_and_includes_only_chosen_columns(self):
        snapshot = self.database()
        before = snapshot.read_bytes(), snapshot.stat().st_mtime_ns
        self.assertIn("wiersze 1", self.import_table(preview=True))
        self.assertFalse(Document.objects.exists())
        self.assertIn("Utworzono szkic", self.import_table())
        self.assertIn("Pominięto duplikat", self.import_table())
        doc = Document.objects.get()
        self.assertEqual((doc.owner, doc.department, doc.status), (self.admin, self.it, "review"))
        self.assertIn("kod: IT-03 | termin: Środa", doc.knowledge_review.draft)
        self.assertNotIn("Tylko w bazie", doc.knowledge_review.draft)
        self.assertFalse(doc.knowledge_review.approved_hash)
        self.assertEqual((snapshot.read_bytes(), snapshot.stat().st_mtime_ns), before)
        self.assertEqual(list(self.folder.iterdir()), [snapshot])

    def test_sqlite_rejects_views_live_databases_unknown_columns_and_outside_paths(self):
        snapshot = self.database()
        for options in (
            {"user": self.reader.username},
            {"table": "podglad"},
            {"table": "sqlite_master"},
            {"columns": ["missing"]},
            {"columns": ["obraz"]},
            {"columns": ["*"]},
            {"database": "../it/terminy.sqlite3"},
            {"database": str(snapshot)},
        ):
            with self.subTest(options=options), self.assertRaises(CommandError):
                self.import_table(**options)
        Path(str(snapshot) + "-wal").touch()
        with self.assertRaises(CommandError):
            self.import_table()
        self.assertFalse(Document.objects.exists())

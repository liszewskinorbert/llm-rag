from django.contrib.auth.models import Group
from .department_acl import scope_token
from datetime import timedelta
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Document, IndexingJob


class WorkbenchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user("test-reader")
        cls.other = get_user_model().objects.create_user("test-other")

        cls.it, _ = Group.objects.get_or_create(name="IT")
        cls.hr, _ = Group.objects.get_or_create(name="Kadry")
        cls.owner.groups.add(cls.it)
        cls.other.groups.add(cls.hr)

    def setUp(self):
        media = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(MEDIA_ROOT=media))
        self.client.force_login(self.owner)

    def doc(self, filename, status="pending", owner=None, **extra):
        return Document.objects.create(owner=owner or self.owner, department=self.hr if owner == self.other else self.it, filename=filename, status=status, **extra)

    def test_questions_separated_sources_escape_and_citation_target(self):
        path = reverse("home")
        src = {"number":1,"document_id":77,"filename":"raport.txt","position":3,"page_number":2,
               "section_title":"Wnioski","excerpt":"<i>Tekst źródłowy</i>"}
        with patch("knowledge.views.ask_with_diagnostics", return_value=("<script>bad()</script> [1]", [src], {})):
            result = self.client.post(path, {"action":"ask","question":"Pytanie"})
        self.assertContains(result, "Pytania do dokumentów")
        self.assertContains(result, 'id="rag-source-1"')
        self.assertContains(result, "Wnioski")
        self.assertContains(result, "&lt;script&gt;bad()&lt;/script&gt;")
        self.assertContains(result, "&lt;i&gt;Tekst źródłowy&lt;/i&gt;")
        self.assertNotContains(result, 'id="indexing-panel"')
        self.assertNotContains(result, "Dodaj dokument")

    def test_documents_owner_statuses_and_markdown(self):
        self.doc("sekretny.txt", owner=self.other)
        self.doc("poprawny.txt", "ready", normalized_text="treść")
        self.doc("niepoprawny.txt", "failed")
        self.doc("zaraz.txt", "processing")
        self.doc("kolejka.txt")
        url = reverse("documents")
        result = self.client.get(url)
        for marker in ('name="files"', "W kolejce", "Przetwarzany", "Gotowy", "Błąd", "Markdown", "aria-current"):
            self.assertContains(result, marker)
        self.assertNotContains(result, "sekretny.txt")
        self.assertContains(result, ">Ponów</button>", count=1)
        result = self.client.get(url, {"status":"failed"})
        self.assertContains(result, "niepoprawny.txt")
        self.assertNotContains(result, "kolejka.txt")

    def test_batch_waits_deduplicates_and_rejects_bad_extension(self):
        def f(name, body):
            return SimpleUploadedFile(name, body)
        response = self.client.post(reverse("documents_upload"), {"files":[
            f("a.txt", b"alpha"), f("a-copy.txt", b"alpha"),
            f("b.md", b"beta"), f("z.exe", b"blob"), f("empty.txt", b""),
        ]}, follow=True)
        self.assertContains(response, "Dodano do analizy: 2")
        self.assertContains(response, "Pominięto duplikaty: 1")
        self.assertEqual(list(Document.objects.order_by("filename").values_list("filename","status")),
                         [("a.txt","review"),("b.md","review")])
        self.assertFalse(IndexingJob.objects.exists())

    def test_batch_cap_has_no_partial_writes(self):
        files = [SimpleUploadedFile(f"{i}.txt", str(i).encode()) for i in range(11)]
        self.client.post(reverse("documents_upload"), {"files":files})
        self.assertEqual(Document.objects.count(), 0)

    def test_owner_only_retry_and_job_limit(self):
        wrong = self.doc("inne.txt", "failed", owner=self.other)
        picked = self.doc("blad.txt", "failed")
        other = self.doc("drugi.txt", "failed")
        pending = self.doc("czeka.txt")
        self.assertEqual(self.client.post(reverse("documents_retry",args=[wrong.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("documents_retry",args=[picked.pk])).status_code, 405)
        with patch("knowledge.workbench_documents.subprocess.Popen") as popen:
            self.client.post(reverse("documents_retry",args=[pending.pk]))
            self.assertFalse(popen.called)
            self.client.post(reverse("documents_retry",args=[picked.pk]))
            args = popen.call_args.args[0]
            self.assertEqual(args[-2:], ["--document-id",str(picked.pk)])
            self.client.post(reverse("documents_retry",args=[other.pk]))
            self.assertEqual(popen.call_count, 1)
        self.assertEqual(IndexingJob.objects.get().limit, 1)
        self.assertEqual(Document.objects.get(pk=picked.pk).status, "pending")
        self.assertEqual(Document.objects.get(pk=other.pk).status, "failed")

    def test_command_indices_only_selected_document_and_respects_owner(self):
        self.doc("starszy.txt")
        target = self.doc("cel.txt")
        foreign = self.doc("obcy.txt", owner=self.other)
        job = IndexingJob.objects.create(owner=self.owner, acl_scope=scope_token(self.owner), limit=1)
        with patch("knowledge.management.commands.process_rag_queue.index_document") as index:
            call_command("process_rag_queue", owner=self.owner.pk, job_id=job.pk, document_id=target.pk, stdout=StringIO())
            self.assertEqual(index.call_args.args[0].pk, target.pk)
            index.reset_mock()
            job2 = IndexingJob.objects.create(owner=self.owner, acl_scope=scope_token(self.owner), limit=1)
            call_command("process_rag_queue", owner=self.owner.pk, job_id=job2.pk, document_id=foreign.pk, stdout=StringIO())
            self.assertFalse(index.called)
        with self.assertRaises(CommandError):
            call_command("process_rag_queue", document_id=target.pk)

    def test_queue_status_scoped_and_spawn_failure_reversible(self):
        self.doc("sekret.txt", "ready", owner=self.other)
        d = self.doc("błąd.txt", "failed")
        with patch("knowledge.workbench_documents.subprocess.Popen", side_effect=OSError):
            self.client.post(reverse("documents_retry",args=[d.pk]))
        d.refresh_from_db()
        self.assertEqual(d.status, "failed")
        status = self.client.get(reverse("documents_status")).json()
        self.assertEqual(status["counts"]["ready"], 0)
        self.assertEqual(status["job"]["status"], "failed")
        self.assertNotIn("output", status["job"])

    def test_expired_queued_job(self):
        job = IndexingJob.objects.create(owner=self.owner, acl_scope=scope_token(self.owner), limit=10)
        IndexingJob.objects.filter(pk=job.pk).update(created_at=timezone.now()-timedelta(minutes=3))
        status = self.client.get(reverse("documents_status")).json()
        self.assertEqual(status["job"]["status"], "failed")

    def test_delete_is_post_and_owner_only(self):
        your = self.doc("własny.txt")
        foreign = self.doc("obcy.txt", owner=self.other)
        self.assertEqual(self.client.get(reverse("documents_delete",args=[your.pk])).status_code, 405)
        self.assertEqual(self.client.post(reverse("documents_delete",args=[foreign.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("documents_delete",args=[your.pk])).status_code, 302)
        self.assertFalse(Document.objects.filter(pk=your.pk).exists())
        self.assertTrue(Document.objects.filter(pk=foreign.pk).exists())

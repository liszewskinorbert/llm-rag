from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook
from reportlab.pdfgen.canvas import Canvas

from . import rag
from .department_acl import scope_token
from .document_import import ImportProblem, approve_batch, import_file, preview
from .ingestion import prepare_document
from .knowledge_review import check_index, digest, file_hash
from .local_models import model_inventory
from .models import Chunk, Document, IndexingJob, KnowledgeReview, KnowledgeReviewConfiguration, QueryLog
from .text_search import search_text


def upload(name="raport.txt", content="Przegląd serwera odbywa się w środę o 17.00."):
    return SimpleUploadedFile(name, content.encode() if isinstance(content, str) else content)


def pdf(*pages):
    output = BytesIO()
    canvas = Canvas(output)
    for text in pages:
        if text:
            canvas.drawString(40, 750, text)
        canvas.showPage()
    canvas.save()
    return output.getvalue()


@override_settings(
    KQG_CLOUD_DEPARTMENTS=(), KQG_LOCAL_REVIEW=True, RAG_PDF_OCR=False, RAG_EMBED_CACHE_ENABLED=False
)
class ImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("editor")
        cls.peer = get_user_model().objects.create_user("peer")
        cls.other = get_user_model().objects.create_user("other")
        cls.it = Group.objects.get(name="IT")
        cls.hr = Group.objects.get(name="Kadry")
        cls.it.user_set.add(cls.user, cls.peer)
        cls.hr.user_set.add(cls.other)

    def setUp(self):
        media = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(MEDIA_ROOT=media, RAG_USAGE_DB_PATH=Path(media) / "usage.sqlite3"))
        self.client.force_login(self.user)
        self.enterContext(
            patch("knowledge.workbench_documents.model_inventory", return_value={"embed": False})
        )

    def submit(self, *files):
        response = self.client.post(
            reverse("documents_upload"), {"files": list(files or (upload(),))}, follow=True
        )
        self.assertEqual(response.status_code, 200)
        return response

    def approve(self, response, **options):
        rows = response.context["rows"]
        data = {
            "confirmed": "yes",
            "index_mode": "text",
            "action": "queue",
            "selected": [row["token"] for row in rows if "token" in row],
        }
        return self.client.post(response.redirect_chain[-1][0], {**data, **options})

    def run_queue(self, **options):
        call_command("process_rag_queue", stdout=StringIO(), stderr=StringIO(), **options)

    @patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected network"))
    def test_explicit_local_approval_and_text_search_without_network(self, network):
        result = self.submit()
        self.assertContains(result, "Przegląd serwera")
        doc = Document.objects.get()
        self.assertEqual(doc.status, "review")
        self.assertFalse(doc.knowledge_review.approved_hash)
        self.approve(result, confirmed="")
        doc.refresh_from_db()
        self.assertEqual(doc.status, "review")
        self.assertFalse(IndexingJob.objects.exists())
        self.approve(result)
        doc.refresh_from_db()
        self.assertEqual(doc.status, "pending")
        self.assertEqual(check_index(doc).report["approved_by"], self.user.pk)
        self.run_queue()
        doc.refresh_from_db()
        self.assertEqual((doc.status, doc.index_mode, doc.embedding_model), ("ready", "text", ""))
        self.assertEqual(doc.chunks.get().vector, [])
        result = self.client.post("/", {"action": "ask", "question": "przeglad serwera"})
        self.assertContains(result, "<mark>Przegląd</mark>")
        self.assertContains(result, "17.00")
        self.assertFalse(network.called)

    def test_note_and_html_are_escaped_in_each_view(self):
        note = "# Test\n<script>bad()</script> Pomoc VPN"
        page = self.client.post(
            reverse("documents_upload"), {"title": "Instrukcja IT", "note": note}, follow=True
        )
        self.assertContains(page, "Instrukcja IT.md")
        self.assertContains(page, "&lt;script&gt;bad()")
        self.approve(page)
        self.run_queue()
        doc = Document.objects.get()
        for result in (
            self.client.get(reverse("document_text", args=[doc.pk])),
            self.client.post("/", {"action": "ask", "mode": "text", "question": "VPN"}),
        ):
            self.assertContains(result, "&lt;script&gt;bad()")
            self.assertNotContains(result, "<script>bad()")
            self.assertIn("no-store", result["Cache-Control"])

    def test_correction_retains_original_rejects_stale_preview_and_indexes_draft(self):
        old = self.submit()
        doc = Document.objects.get()
        edit_url = reverse("document_edit", args=[doc.pk])
        edit = self.client.get(edit_url)
        new_draft = "Spotkanie przeniesione na poniedziałek.\r\nSala 30."
        post = {"draft": new_draft, "version": edit.context["version"], "action": "save"}
        new = self.client.post(edit_url, post, follow=True)
        self.assertContains(new, "poniedziałek")
        stale = self.client.post(edit_url, {**post, "draft": "Inna karta"})
        self.assertContains(stale, "innej karcie")
        self.assertContains(stale, "Inna karta")
        self.approve(old)
        self.assertEqual(Document.objects.get().status, "review")
        self.approve(new)
        self.run_queue()
        doc.refresh_from_db()
        self.assertIn("środę", Path(doc.file.path).read_text())
        self.assertIn("środę", doc.knowledge_review.original)
        self.assertEqual(doc.knowledge_review.draft, new_draft.replace("\r\n", "\n"))
        self.assertIn("poniedziałek", doc.normalized_text)
        self.assertFalse(search_text(self.user, "środę"))
        self.assertEqual(len(search_text(self.user, "poniedzialek")), 1)

    def test_correction_validates_content_and_can_reset_to_original(self):
        self.submit()
        doc = Document.objects.get()
        url = reverse("document_edit", args=[doc.pk])
        version = self.client.get(url).context["version"]
        result = self.client.post(url, {"draft": "hasło: testowe123", "version": version})
        self.assertContains(result, "hasło lub klucz")
        self.assertNotIn("testowe123", KnowledgeReview.objects.get().draft)
        self.client.post(url, {"draft": "Inne spotkanie", "version": version})
        edit = self.client.get(url)
        self.assertContains(edit, "Przywróć tekst")
        result = self.client.post(url, {"version": edit.context["version"], "action": "reset"}, follow=True)
        self.assertContains(result, "środę")
        review = KnowledgeReview.objects.get()
        self.assertEqual(review.draft, review.original)
        self.assertFalse(review.approved_hash)

    def test_upload_error_returns_the_authors_input_outside_of_urls_and_caches(self):
        result = self.client.post(
            reverse("documents_upload"), {"title": "Błędny/tytuł", "note": "Tekst <do poprawy>"}
        )
        self.assertContains(result, "bez ukośników")
        self.assertContains(result, 'data-source="from-text"')
        self.assertContains(result, 'value="Błędny/tytuł"')
        self.assertContains(result, "Tekst &lt;do poprawy&gt;")
        self.assertIn("no-store", result["Cache-Control"])
        self.assertFalse(Document.objects.exists())

    def test_peer_can_only_download_the_published_document(self):
        result = self.submit()
        doc = Document.objects.get()
        link = reverse("download_document", args=[doc.pk])
        self.client.force_login(self.peer)
        self.assertEqual(self.client.get(link).status_code, 404)
        self.assertEqual(self.client.get(reverse("document_edit", args=[doc.pk])).status_code, 404)
        self.client.force_login(self.user)
        self.approve(result)
        self.run_queue()
        self.client.force_login(self.peer)
        download = self.client.get(link)
        self.assertEqual(download.status_code, 200)
        self.assertTrue(download["Content-Disposition"].startswith("attachment"))
        self.assertIn("środę", b"".join(download.streaming_content).decode())

    @override_settings(KQG_CLOUD_DEPARTMENTS=("IT",))
    @patch("knowledge.review_views.analyze", side_effect=ValidationError("Błąd usługi"))
    def test_cloud_failure_keeps_the_draft_and_answers_without_recording_approval(self, analyze):
        page = self.submit()
        self.assertContains(page, "Brakuje aktywnego profilu OpenAI")
        self.assertNotContains(page, "Rozpocznij analizę w OpenAI")
        doc = Document.objects.get()
        url = reverse("review_document", args=[doc.pk])
        self.client.post(url, {"action": "analyze"})
        analyze.assert_not_called()
        original = "Pytania kontrolne"
        review = KnowledgeReview.objects.create(
            document=doc,
            original=original,
            draft=original,
            source_hash=file_hash(doc),
            validated_hash=digest(original),
            report={
                "kind": "Instrukcja",
                "summary": "Test",
                "comparisons": [],
                "exact_ids": [],
                "missing": [{"label": "Termin", "question": "Kiedy?", "reason": "Brak", "critical": True}],
            },
        )
        post = {
            "action": "validate",
            "consent": "yes",
            "draft": "Moja poprawka <test>",
            "field_0": "Spotkanie w sobotę",
            "revision": review.updated_at.isoformat(),
        }
        result = self.client.post(url, post)
        self.assertContains(result, "Błąd usługi")
        self.assertContains(result, "Moja poprawka &lt;test&gt;")
        self.assertContains(result, "Spotkanie w sobotę")
        analyze.assert_called_once()
        review.refresh_from_db()
        self.assertEqual(review.draft, original)
        self.assertFalse(review.approved_hash)

    def test_mixed_batch_rejects_bad_files_and_recognizes_same_text(self):
        response = self.submit(
            upload("plik.txt", "Zażółć GĘŚLĄ"),
            upload("drugi.md", "  ZAŻÓŁĆ   gęślą\n".encode("cp1250")),
            upload("a.xlsx", b"no-workbook"),
            upload("skan.pdf", pdf("")),
            upload("zly.txt", b"\x00\x04"),
            upload("sekret.md", "hasło: testowe123"),
        )
        self.assertEqual(Document.objects.count(), 1)
        for text in ("duplikaty: 1", "skan.pdf", "OCR", "zly.txt", "hasło lub klucz", "a.xlsx"):
            self.assertContains(response, text)
        self.assertNotContains(response, "testowe123")
        self.assertEqual(len([f for f in Path(Document.objects.get().file.path).parent.iterdir()]), 1)

    def _upload_second_version(self):
        self.approve(self.submit())
        self.run_queue()
        previous = Document.objects.get()
        page = self.submit(upload("raport.txt", "Przegląd odwołany, dyżur w niedzielę o 11."))
        return previous, page, page.context["rows"][0]["replacement_token"]

    def test_replacement_is_optional_and_retires_only_after_success(self):
        previous, page, token = self._upload_second_version()
        self.assertContains(page, "Porównaj z wersją")
        self.assertContains(page, "Pokaż różnice w tekście")
        self.assertContains(page, "<del>Przegląd serwera")
        self.assertContains(page, "<ins>Przegląd odwołany")
        self.approve(page, replace=[token])
        previous.refresh_from_db()
        self.assertEqual(previous.status, "ready")
        self.assertEqual(len(search_text(self.user, "środę")), 1)
        self.run_queue()
        previous.refresh_from_db()
        self.assertEqual(previous.status, "superseded")
        self.assertTrue(previous.chunks.exists())
        self.assertTrue(Path(previous.file.path).exists())
        self.assertEqual(len(search_text(self.user, "środę")), 0)
        self.assertEqual(len(search_text(self.user, "niedzielę")), 1)
        self.assertEqual(Document.objects.filter(status="ready").count(), 1)

    def test_keep_both_versions_by_default(self):
        _, page, _ = self._upload_second_version()
        self.approve(page)
        self.run_queue()
        self.assertEqual(Document.objects.filter(status="ready").count(), 2)

    @patch("knowledge.rag.embeddings", side_effect=ValueError("test"))
    def test_failed_replacement_preserves_published_document(self, embed):
        previous, page, token = self._upload_second_version()
        self.approve(page, replace=[token], index_mode="hybrid")
        self.run_queue()
        previous.refresh_from_db()
        self.assertEqual(previous.status, "ready")
        self.assertEqual(len(search_text(self.user, "środę")), 1)
        self.assertEqual(Document.objects.exclude(pk=previous.pk).get().status, "failed")

    def test_edited_or_stale_replacement_targets_are_rejected(self):
        previous, page, token = self._upload_second_version()
        self.approve(page, replace=["invalid"])
        new_doc = Document.objects.exclude(pk=previous.pk).get()
        self.assertEqual(new_doc.status, "review")
        Document.objects.filter(pk=previous.pk).update(index_revision=2)
        self.approve(page, replace=[token])
        new_doc.refresh_from_db()
        self.assertEqual(new_doc.status, "review")
        fresh = self.client.get(page.redirect_chain[-1][0])
        row = fresh.context["rows"][0]
        self.client.post(
            page.redirect_chain[-1][0],
            {
                "selected": [row["token"]],
                "confirmed": "yes",
                "index_mode": "text",
                "action": "queue",
                "replace": [row["replacement_token"]],
            },
        )
        self.assertEqual(Document.objects.get(pk=new_doc.pk).status, "pending")
        Document.objects.filter(pk=previous.pk).update(index_revision=3)
        self.run_queue()
        previous.refresh_from_db()
        new_doc.refresh_from_db()
        self.assertEqual((previous.status, new_doc.status), ("ready", "review"))

    def test_never_offer_replacing_another_authors_file(self):
        self.approve(self.submit())
        self.run_queue()
        self.client.force_login(self.peer)
        page = self.submit(upload("raport.txt", "Mój inny raport"))
        self.assertContains(page, "obie wersje")
        self.assertNotContains(page, 'name="replace"')

    def test_resume_combines_only_manageable_drafts_in_one_department(self):
        self.user.groups.add(self.hr)
        for group, number in ((self.it, 3), (self.hr, 2)):
            for idx in range(number):
                import_file(self.user, group, upload(f"doc-{idx}.txt", f"Tekst nr {idx}"))
        import_file(self.peer, self.it, upload("other.txt", "Tekst autora 2"))
        page = self.client.get(reverse("documents"))
        groups = page.context["review_groups"]
        self.assertEqual({name: count for name, count, _ in groups}, {"IT": 3, "Kadry": 2})
        for name, count, link in groups:
            preview_page = self.client.get(link)
            self.assertEqual(preview_page.context["group"].name, name)
            self.assertEqual(preview_page.context["selectable"], count)

    def test_foreign_content_not_used_for_duplicate_detection(self):
        self.submit()
        self.client.force_login(self.other)
        page = self.submit()
        self.assertNotContains(page, "Pominięto duplikaty")
        self.assertEqual(Document.objects.count(), 2)

    def test_approval_is_bound_to_file_department_user_and_version(self):
        response = self.submit()
        doc = Document.objects.get()
        self.client.force_login(self.peer)
        self.assertEqual(self.approve(response).status_code, 404)
        self.client.force_login(self.user)
        self.approve(response, selected=["invalid"])
        self.assertFalse(KnowledgeReview.objects.get().approved_hash)
        review = doc.knowledge_review
        review.save()
        self.approve(response)
        self.assertFalse(KnowledgeReview.objects.get().approved_hash)
        self.user.groups.add(self.hr)
        Document.objects.filter(pk=doc.pk).update(department=self.hr)
        self.approve(response)
        self.assertFalse(KnowledgeReview.objects.get().approved_hash)

    def test_stale_file_aborts_entire_batch(self):
        response = self.submit(upload(), upload("pismo.md", "Oddzielny tekst"))
        Path(Document.objects.last().file.path).write_text("zmiana")
        self.approve(response)
        self.assertEqual(Document.objects.filter(status="review").count(), 2)
        self.assertFalse(KnowledgeReview.objects.exclude(approved_hash="").exists())

    @patch("knowledge.workbench_documents.subprocess.Popen")
    def test_worker_starts_only_selected_ids_and_leaves_existing_queue_alone(self, start):
        first = self.submit()
        self.approve(first)
        batch = self.submit(upload("A.txt", "Drugi"), upload("B.txt", "Trzeci"), upload("C.txt", "Czwarty"))
        tokens = [r["token"] for r in batch.context["rows"]]
        self.approve(batch, action="start", selected=tokens[:2])
        start.assert_called_once()
        job = IndexingJob.objects.get()
        self.run_queue(owner=self.user.pk, job_id=job.pk)
        self.assertEqual(
            list(Document.objects.order_by("pk").values_list("status", flat=True)),
            ["pending", "ready", "ready", "review"],
        )
        job.refresh_from_db()
        self.assertEqual((job.succeeded, job.total), (2, 2))

    @patch("knowledge.workbench_documents.subprocess.Popen")
    def test_scheduled_never_launches_on_approval(self, start):
        KnowledgeReviewConfiguration.objects.filter(pk=1).update(indexing_mode="scheduled")
        self.approve(self.submit(), action="start")
        self.assertEqual(Document.objects.get().status, "pending")
        start.assert_not_called()

    def test_explicit_cloud_department_does_not_allow_local_workaround(self):
        result = self.submit()
        with self.settings(KQG_CLOUD_DEPARTMENTS=("IT",)):
            self.approve(result)
            doc = Document.objects.get()
            self.assertEqual(doc.status, "review")
            check = self.client.get(result.redirect_chain[-1][0])
            self.assertFalse(check.context["selectable"])
            other = self.submit(upload("nowy.md", "Wymagana kontrola"))
            self.assertContains(other, "OpenAI")
            self.assertFalse(KnowledgeReview.objects.filter(document__filename="nowy.md").exists())

    def test_legacy_cloud_report_cannot_be_replaced_by_local_review(self):
        doc, _ = import_file(self.user, self.it, upload())
        review = doc.knowledge_review
        review.report = {"missing": [{"critical": True, "label": "Weryfikacja"}]}
        review.save()
        with self.assertRaises(ImportProblem):
            preview(doc, self.user, review)

    def test_policy_change_before_worker_requires_new_approval(self):
        self.approve(self.submit())
        with self.settings(KQG_LOCAL_REVIEW=False):
            self.run_queue()
            doc = Document.objects.get()
            self.assertEqual(doc.status, "review")
            with self.assertRaises(ValidationError):
                check_index(doc)
            self.assertFalse(doc.chunks.exists())

    def test_review_older_synced_document_without_preview_writes(self):
        doc = Document.objects.create(owner=self.user, department=self.it, filename="old.txt", file=upload())
        data = preview(doc, self.user, None)
        self.assertFalse(KnowledgeReview.objects.exists())
        approve_batch(self.user, [data["token"]], "text", [doc.pk])
        self.assertEqual(Document.objects.get().status, "pending")

    def test_preserve_pdf_page_numbers_after_review(self):
        response = self.submit(upload("test.pdf", pdf("Page one", "", "Page three")))
        self.assertContains(response, "Pominięto strony bez tekstu: 2")
        self.approve(response)
        self.run_queue()
        self.assertEqual(
            list(Chunk.objects.order_by("position").values_list("page_number", flat=True)), [1, 3]
        )

    def test_corrected_scan_keeps_original_page_references_only_with_intact_headers(self):
        self.submit(upload("test.pdf", pdf("Original one", "", "Page three")))
        link = reverse("document_edit", args=[Document.objects.get().pk])
        form = self.client.get(link)
        draft = form.context["draft"].replace("Original", "Corrected")
        self.client.post(link, {"version": form.context["version"], "draft": draft})
        report = KnowledgeReview.objects.get().report
        self.assertEqual([row[1] for row in report["layout"]], [1, 3])
        form = self.client.get(link)
        page = self.client.post(
            link,
            {"version": form.context["version"], "draft": draft.replace("Strona 3", "Strona 4")},
            follow=True,
        )
        self.assertContains(page, "bez numerów stron")
        self.approve(page)
        self.run_queue()
        self.assertFalse(Chunk.objects.filter(page_number__isnull=False).exists())

    @override_settings(RAG_PDF_OCR=True)
    @patch("knowledge.ingestion.read_scan", return_value="Treść z OCR")
    def test_ocr_only_for_blank_pages_and_reuse_approved_text(self, scan):
        response = self.submit(upload("scan.pdf", pdf("Page one", "")))
        self.approve(response)
        self.run_queue()
        self.assertEqual(scan.call_count, 1)
        self.assertIn("Treść z OCR", Chunk.objects.get(page_number=2).text)

    @patch("knowledge.rag.embeddings", side_effect=ValueError("test"))
    def test_failed_upgrade_keeps_old_text_search_online(self, embed):
        self.approve(self.submit())
        self.run_queue()
        doc = Document.objects.get()
        before = doc.chunks.get()
        with self.assertRaises(ValueError):
            rag.index_document(doc, upgrade=True)
        doc.refresh_from_db()
        self.assertEqual((doc.status, doc.index_mode, doc.index_revision), ("ready", "text", 1))
        self.assertEqual(doc.chunks.get().pk, before.pk)
        self.assertEqual(len(search_text(self.user, "serwera")), 1)

    @patch("knowledge.rag.answer", return_value="Przegląd [1]")
    @patch("knowledge.rag.embeddings", return_value=[[1, 0]])
    def test_upgrade_scoped_qa_and_separate_answer_caches(self, embed, answer):
        response = self.submit(upload(), upload("inna.txt", "Przegląd sprzętu w czwartek."))
        self.approve(response)
        self.run_queue()
        first, second = Document.objects.order_by("pk")
        for doc in (first, second):
            rag.index_document(doc, upgrade=True)
        for doc in (first, second, first):
            result = self.client.post("/", {"action": "ask", "question": "Przegląd", "document": doc.pk})
            self.assertEqual([s["document_id"] for s in result.context["sources"]], [doc.pk])
        self.assertTrue(result.context["diagnostics"]["cache_hit"])
        self.assertEqual(answer.call_count, 2)
        self.assertNotIn("czwartek", answer.call_args_list[0].args[1])
        self.assertNotIn("środę", answer.call_args_list[1].args[1])

        history = self.client.get(reverse("history"))
        self.assertEqual({q.target_document_id for q in history.context["queries"]}, {first.pk, second.pk})
        self.assertContains(history, "inna.txt")
        self.assertContains(history, "raport.txt")
        self.assertContains(history, f"/documents/{first.pk}/text/#chunk-")
        Document.objects.filter(pk=first.pk).update(department=self.hr)
        self.assertNotContains(self.client.get(reverse("history")), "raport.txt")

    def test_history_paginates_beyond_one_hundred_and_checks_scope_even_without_sources(self):
        token = scope_token(self.user)
        QueryLog.objects.bulk_create(
            [
                QueryLog(owner=self.user, acl_scope=token, question=f"Środa {i}", model_name="test")
                for i in range(104)
            ]
        )
        hidden = Document.objects.create(owner=self.other, department=self.hr, filename="hr.txt")
        item = QueryLog.objects.create(
            owner=self.user,
            acl_scope=token,
            question="Środa tajne",
            model_name="test",
            target_document_id=hidden.pk,
        )
        page = self.client.get(reverse("history"), {"q": "środa", "page": 5})
        self.assertEqual(page.context["pending_total"], 104)
        self.assertEqual(len(page.context["queries"]), 4)
        self.assertContains(page, "Środa 0")
        self.assertNotContains(page, "tajne")
        self.assertEqual(
            self.client.post(reverse("feedback", args=[item.pk]), {"feedback": "bad"}).status_code, 404
        )
        item = page.context["queries"][0]
        result = self.client.post(
            reverse("feedback", args=[item.pk]),
            {"feedback": "good", "q": "środa", "status": "all", "page": 5},
            follow=True,
        )
        self.assertEqual(result.context["history_page"].number, 5)
        self.assertEqual(result.context["rated_total"], 1)
        self.assertContains(result, "Ocena zatwierdzona")

    def test_unauthorized_documents_are_not_searchable(self):
        self.approve(self.submit())
        self.run_queue()
        doc = Document.objects.get()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("document_text", args=[doc.pk])).status_code, 404)
        self.assertEqual(self.client.get("/", {"document": doc.pk}).status_code, 404)
        self.assertEqual(
            self.client.post("/", {"document": doc.pk, "action": "ask", "question": "serwera"}).status_code,
            404,
        )
        self.assertEqual(search_text(self.other, "serwera"), [])
        self.client.force_login(self.peer)
        self.assertEqual(self.client.post(reverse("documents_upgrade", args=[doc.pk])).status_code, 404)

    def test_text_identifiers_match_typographic_hyphens_and_time_separators(self):
        self.approve(
            self.submit(
                upload("procedura.txt", "Zgłoszenie HD‑05 przyjęto o 17.00."),
                upload("inna.txt", "Zgłoszenie HD-06 przyjęto o 14.00."),
            )
        )
        self.run_queue()
        for question in ("zgłoszenie HD-05", "HD_05", "17:00"):
            matches = search_text(self.user, question)
            self.assertEqual([r["chunk"].document.filename for r in matches], ["procedura.txt"])

    def test_cached_term_counts_recheck_body_scope_and_language(self):
        self.approve(self.submit())
        self.run_queue()
        self.assertTrue(search_text(self.user, "przeglad"))
        self.assertFalse(search_text(self.other, "przeglad"))
        Chunk.objects.update(text="Modernizacja komputera")
        self.assertFalse(search_text(self.user, "przeglad"))
        self.assertTrue(search_text(self.user, "komputera"))
        with patch(
            "knowledge.text_search.morphology.state", return_value=(lambda word: word.rstrip("a"), "test")
        ):
            self.assertTrue(search_text(self.user, "komputer"))
        with patch("knowledge.text_search.morphology.state", return_value=(None, "")):
            self.assertFalse(search_text(self.user, "komputer"))
        self.user.groups.clear()
        self.assertFalse(search_text(self.user, "komputera"))

    def test_filters_combine_and_handle_polish_case(self):
        self.submit(upload("Żółć.txt", "Raport IT"), upload("Drugi.md", "Raport dwa"))
        page = self.client.get(
            reverse("documents"), {"q": "żÓŁ", "department": self.it.pk, "mine": 1, "status": "review"}
        )
        self.assertContains(page, "Żółć.txt")
        self.assertNotContains(page, "Drugi.md")


class SpreadsheetTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))

    def test_csv_quotes_newlines_and_polish_characters(self):
        path = self.path / "tabela.csv"
        path.write_text('Kod;Treść\nHD-05;"Środa; 15:00"\nHD-06;"Nowa\nlinia"\n', encoding="utf-8-sig")
        markdown, chunks = prepare_document(path)
        self.assertIn("Kod: HD-05 | Treść: Środa; 15:00", markdown)
        self.assertIn("Treść: Nowa linia", markdown)
        self.assertEqual(chunks[0][2], "Tabela CSV")

    def test_xlsx_multiple_sheets_exclude_formulas_and_hidden_sheets(self):
        path = self.path / "konto.xlsx"
        book = Workbook()
        book.active.title = "Sprzęt"
        book.active.append(["Symbol", "Opis", "Aktywne"])
        book.active.append(["ID-91", "Mysz", False])
        book.active.append(["ID-92", "Tajny wiersz", True, "Tajne dane"])
        book.active.append(["ID-93", "Widoczne", True, "Tajna kolumna"])
        book.active.row_dimensions[3].hidden = True
        book.active.column_dimensions["D"].hidden = True
        hidden = book.create_sheet("Sekret")
        hidden.append(["A"])
        hidden.append(["ukryty tekst"])
        hidden.sheet_state = "hidden"
        public = book.create_sheet("Ceny")
        public.append(["Ilość", "Koszt", "Obliczenie"])
        public.append([0, 15, "=A2*B2"])
        book.save(path)
        text, chunks = prepare_document(path)
        self.assertNotIn("ukryty tekst", text)
        self.assertNotIn("=A2", text)
        self.assertIn("Aktywne: False", text)
        self.assertNotIn("Tajny wiersz", text)
        self.assertNotIn("Tajna kolumna", text)
        self.assertIn("Wiersz 4 · Symbol: ID-93", text)
        self.assertIn("Ilość: 0", text)
        self.assertEqual([c[2] for c in chunks], ["Sprzęt", "Ceny"])

    def test_reject_empty_table_and_corrupt_archive(self):
        for name in ("bad.xlsx", "bad.docx", "empty.csv"):
            path = self.path / name
            path.write_bytes(b"header")
            with self.assertRaises(ImportProblem):
                prepare_document(path)


@patch("knowledge.local_models.current_config", return_value=None)
@patch("knowledge.local_models.requests.get")
class ModelInventoryTests(TestCase):
    @override_settings(
        OLLAMA_URL="http://127.0.0.1:11434/", OLLAMA_EMBED_MODEL="bge", OLLAMA_CHAT_MODEL="chat:7b"
    )
    def test_inventory_uses_only_tags_and_matches_default_tag(self, request, config):
        request.return_value.status_code = 200
        request.return_value.json.return_value = {"models": [{"name": "bge:latest"}, {"model": "chat:1b"}]}
        result = model_inventory()
        self.assertTrue(result["embed"])
        self.assertFalse(result["chat"])
        request.assert_called_once_with(
            "http://127.0.0.1:11434/api/tags", timeout=(0.6, 1.5), allow_redirects=False
        )
        request.return_value.status_code = 302
        self.assertFalse(model_inventory()["connection"])

    def test_refuses_remote_hosts_and_user_settings(self, request, config):
        for url in (
            "http://example.org:11434",
            "http://localhost:11434/test",
            "http://other@localhost:11434",
        ):
            with self.settings(OLLAMA_URL=url):
                self.assertFalse(model_inventory()["connection"])
        request.assert_not_called()

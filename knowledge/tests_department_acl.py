from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from . import rag
from .department_acl import scope_token, department_root
from .models import Document, Chunk, FolderSource, QueryLog, IndexingJob
from .sync import resolve_folder, sync_folder


class DepartmentIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.it = Group.objects.get(name="IT")
        cls.hr = Group.objects.get(name="Kadry")
        cls.board = Group.objects.get(name="Zarząd")
        cls.it_a = user.objects.create_user(username="it-a")
        cls.it_b = user.objects.create_user(username="it-b")
        cls.hr_a = user.objects.create_user(username="hr-a")
        cls.outside = user.objects.create_user(username="other", is_staff=True)
        cls.manager = user.objects.create_user(username="board-reader")
        cls.admin = user.objects.create_superuser(username="admin-auth")
        cls.it.user_set.add(cls.it_a, cls.it_b)
        cls.hr.user_set.add(cls.hr_a)
        cls.board.user_set.add(cls.manager)

    def setUp(self):
        media = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(MEDIA_ROOT=media, RAG_USAGE_DB_PATH=Path(media)/"usage.sqlite3"))

    def doc(self, owner, group, name):
        return Document.objects.create(owner=owner, department=group,
            filename=name, status="ready", normalized_text="przetworzony " + name,
            file=SimpleUploadedFile(name, name.encode()), embedding_model="ollama:sample")

    def page(self, name):
        return self.client.get(reverse(name))

    def test_collection_group_visibility_no_group_and_management(self):
        self.doc(self.it_b,self.it,"it-visible.txt")
        self.doc(self.hr_a,self.hr,"hr-restricted.txt")
        self.doc(self.it_a,None,"bez-dzialu.txt")
        for user, yes, no in ((self.it_a,["it-visible"],["hr-restricted","bez-dzialu"]),
                (self.outside,[],["it-visible","hr-restricted","bez-dzialu"]),
                (self.manager,["it-visible","hr-restricted","bez-dzialu"],[]),
                (self.admin,["it-visible","hr-restricted","bez-dzialu"],[])):
            self.client.force_login(user)
            r=self.page("documents")
            for marker in yes:
                self.assertContains(r,marker)
            for marker in no:
                self.assertNotContains(r,marker)
        self.it_a.groups.add(self.hr)
        self.client.force_login(self.it_a)
        self.assertContains(self.page("documents"),"hr-restricted")

    def test_direct_download_and_markdown_deny_cross_department(self):
        visible=self.doc(self.it_b,self.it,"it.txt")
        restricted=self.doc(self.hr_a,self.hr,"kadry.txt")
        self.client.force_login(self.it_a)
        for route in ("download_document","preview_document"):
            self.assertEqual(self.client.get(reverse(route,args=[restricted.pk])).status_code,404)
            response=self.client.get(reverse(route,args=[visible.pk]))
            self.assertEqual(response.status_code,200)
            self.assertIn("no-store",response["Cache-Control"])
            # Django's test client closes a streamed response when it is consumed.
            body = b"".join(response.streaming_content) if response.streaming else response.content
            self.assertIn(b"it.txt", body)
        self.client.force_login(self.manager)
        response=self.client.get(reverse("download_document",args=[restricted.pk]))
        self.assertEqual(response.status_code,200)
        self.assertEqual(b"".join(response.streaming_content), b"kadry.txt")

    def test_upload_assigns_group_and_rejects_foreign_post(self):
        self.client.force_login(self.it_a)
        for group in (self.hr,self.it):
            self.client.post(reverse("documents_upload"),
                {"department":group.pk,"files":SimpleUploadedFile("alpha.txt",b"data")})
        doc=Document.objects.get()
        self.assertEqual(doc.department_id,self.it.id)
        self.assertTrue(doc.file.name.startswith(f"documents/groups/{self.it.pk}/"))

    def test_board_can_read_but_not_delete_other_users_document(self):
        d=self.doc(self.hr_a,self.hr,"kadry.txt")
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(reverse("documents_delete",args=[d.pk])).status_code,404)
        self.assertEqual(self.client.post(reverse("delete",args=[d.pk])).status_code,404)
        self.assertTrue(Document.objects.filter(pk=d.pk).exists())

    def test_staff_flag_and_explicit_permission_do_not_grant_admin(self):
        self.outside.user_permissions.add(Permission.objects.get(codename="change_user"))
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(reverse("admin:auth_user_change",args=[self.outside.pk])).status_code,302)
        self.assertEqual(self.client.post(reverse("admin:auth_user_change",args=[self.outside.pk]),{"is_superuser":"on"}).status_code,302)
        self.outside.refresh_from_db()
        self.assertFalse(self.outside.is_superuser)
        self.assertEqual(self.client.post(reverse("add_folder"),{"relative_path":"."}).status_code,403)

    def test_group_scope_restricts_fragments_before_model(self):
        it=self.doc(self.it_b,self.it,"it.txt")
        hr=self.doc(self.hr_a,self.hr,"kadry.txt")
        for doc, word in ((it,"TEST_TRESC_IT"),(hr,"TEST_TRESC_HR")):
            Chunk.objects.create(document=doc,position=0,text=word,vector=[1,0])
        def ranking(question, vector, chunks, **opts):
            self.assertEqual([x.document_id for x in chunks],[it.pk])
            return [(1.,1.,chunks[0],{"bm25":1.,"ranking_score":1.,"exact_identifier":False})]
        with patch("knowledge.rag.embedding_identifier",return_value="ollama:sample"),              patch("knowledge.rag.embeddings",return_value=[[1,0]]),              patch("knowledge.rag.answer",return_value="ODP ACL [1]") as llm,              patch("knowledge.rag.rank_chunks" if hasattr(rag, "rank_chunks") else "knowledge.ranking.rank_chunks",side_effect=ranking),              patch("knowledge.rag.allow_model_data"):
            _,sources,_=rag.ask_with_diagnostics(self.it_a,"test")
            self.assertEqual([x["document_id"] for x in sources],[it.pk])
            self.assertIn("TEST_TRESC_IT",llm.call_args.args[1])
            self.assertNotIn("TEST_TRESC_HR",llm.call_args.args[1])
            self.it_a.groups.remove(self.it)
            _,sources,diag=rag.ask_with_diagnostics(self.it_a,"test")
            self.assertEqual(sources,[])
            self.assertFalse(diag["cache_hit"])
            self.assertEqual(llm.call_count,1)

    def test_acl_revoked_hides_history_and_legacy_rows(self):
        d=self.doc(self.it_b,self.it,"it.txt")
        QueryLog.objects.create(owner=self.it_a,question="dowód_acl",answer="nowa treść",model_name="base",
                                acl_scope=scope_token(self.it_a),sources=[{"document_id":d.pk}])
        QueryLog.objects.create(owner=self.it_a,question="stare_pytanie",answer="bez polityki",model_name="base")
        self.client.force_login(self.it_a)
        self.assertContains(self.page("history"),"dowód_acl")
        self.assertNotContains(self.page("history"),"stare_pytanie")
        self.it_a.groups.remove(self.it)
        self.assertNotContains(self.page("history"),"dowód_acl")

    def test_reassignment_withdraws_history_even_with_same_membership(self):
        d=self.doc(self.it_b,self.it,"it.txt")
        row=QueryLog.objects.create(owner=self.it_a,question="przeniesiony_dokument",answer="treść",
            model_name="base",acl_scope=scope_token(self.it_a),sources=[{"document_id":d.pk}])
        self.client.force_login(self.it_a)
        self.assertContains(self.page("history"),"przeniesiony_dokument")
        Document.objects.filter(pk=d.pk).update(department=self.hr)
        self.assertNotContains(self.page("history"),"przeniesiony_dokument")
        self.assertEqual(self.client.post(reverse("feedback",args=[row.pk]),{"feedback":"good"}).status_code,404)

    def test_legacy_queue_hides_previous_membership_and_raw_output(self):
        IndexingJob.objects.create(owner=self.it_a,acl_scope=scope_token(self.it_a),status="failed",output="tajny plik.txt")
        self.client.force_login(self.it_a)
        self.assertNotContains(self.page("indexing_status"),"tajny plik")
        self.assertIsNotNone(self.page("documents_status").json()["job"])
        self.it_a.groups.remove(self.it)
        self.assertIsNone(self.page("documents_status").json()["job"])

    def test_separate_sync_roots_and_legacy_folders_fail_closed(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(RAG_SYNC_ROOT=str(root)))
        call_command("setup_rag_departments",stdout=StringIO())
        self.assertTrue(department_root(self.hr).samefile(root / "kadry"))
        (root/"it"/"procedura.txt").write_text("test IT",encoding="utf-8")
        (root/"kadry"/"hr_only.txt").write_text("test HR",encoding="utf-8")
        source=FolderSource.objects.create(owner=self.admin,department=self.it,relative_path=".")
        result=sync_folder(source,defer_index=True)
        self.assertEqual(result["added"],1)
        self.assertTrue(Document.objects.filter(filename="procedura.txt",department=self.it).exists())
        self.assertFalse(Document.objects.filter(filename="hr_only.txt").exists())
        source.relative_path="../kadry"
        with self.assertRaises((ValueError,FileNotFoundError)):
            resolve_folder(source)
        source.relative_path="."
        source.department=None
        with self.assertRaises(ValueError):
            resolve_folder(source)

    @override_settings(RAG_ACL_ALLOW_REMOTE_MODELS=False)
    def test_remote_provider_blocked_before_llm(self):
        with patch("knowledge.rag.llm_provider",return_value="openai"), patch("knowledge.rag.answer") as call:
            with self.assertRaises(PermissionDenied):
                rag.ask_with_diagnostics(self.it_a,"local only")
            call.assert_not_called()

    def test_explicit_legacy_classification_copies_without_deletion(self):
        doc=self.doc(self.it_a,None,"archiwalny.txt")
        storage=doc.file.storage
        original=doc.file.name
        call_command("classify_rag_document",doc.pk,department="IT",stdout=StringIO())
        doc.refresh_from_db()
        self.assertIsNone(doc.department_id)
        call_command("classify_rag_document",doc.pk,department="IT",apply=True,stdout=StringIO())
        doc.refresh_from_db()
        self.assertEqual(doc.department,self.it)
        self.assertTrue(doc.file.name.startswith(f"documents/groups/{self.it.pk}/"))
        self.assertTrue(storage.exists(doc.file.name))
        self.assertTrue(storage.exists(original))

    def test_private_media_has_no_direct_http_route(self):
        doc=self.doc(self.hr_a,self.hr,"niewidoczny.txt")
        self.client.force_login(self.it_a)
        self.assertEqual(self.client.get(doc.file.url).status_code,404)

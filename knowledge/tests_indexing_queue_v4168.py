from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from .models import Document, IndexingJob, KnowledgeReviewConfiguration
from .department_acl import scope_token
from .indexing_queue import eligible_documents
from .workbench_documents import start_after_approval
from . import tests_knowledge_review as fixture
from .knowledge_review import digest, file_hash


class QueueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.admin = U.objects.create_superuser(username='queue_admin', password='test-pass')
        cls.it = U.objects.create_user(username='queue_it')
        cls.other = U.objects.create_user(username='queue_other')
        cls.board = U.objects.create_user(username='queue_board')
        cls.staff = U.objects.create_user(username='queue_staff', is_staff=True)
        group = Group.objects.get_or_create(name='IT')[0]
        hr = Group.objects.get_or_create(name='Kadry')[0]
        cls.it.groups.add(group); cls.other.groups.add(hr); cls.staff.groups.add(group)
        cls.board.groups.add(Group.objects.get_or_create(name='Zarząd')[0])
        cls.doc = Document.objects.create(owner=cls.it, department=group, filename='HD-05.txt', status='pending')
        cls.foreign = Document.objects.create(owner=cls.other, department=hr, filename='HR.txt', status='pending')
        cls.unassigned = Document.objects.create(owner=cls.it, filename='unassigned.txt', status='pending')

    def test_scopes(self):
        self.assertEqual(set(eligible_documents(self.admin).values_list('pk',flat=True)),{self.doc.pk,self.foreign.pk})
        self.assertEqual(list(eligible_documents(self.it).values_list('pk',flat=True)),[self.doc.pk])
        self.assertFalse(eligible_documents(self.staff).exists())
        self.assertFalse(eligible_documents(self.board).exists())

    @patch('knowledge.workbench_documents.subprocess.Popen')
    def test_admin_can_start_foreign_pending(self,popen):
        self.client.force_login(self.admin)
        page=self.client.get(reverse('documents'))
        self.assertTrue(page.context['pending_owned']); self.assertEqual(page.context['eligible_count'],2)
        self.client.post(reverse('documents_start'))
        self.client.post(reverse('documents_start'))
        self.assertEqual(popen.call_count,1)
        job=IndexingJob.objects.get(owner=self.admin)
        self.assertEqual(job.acl_scope,scope_token(self.admin))
        self.assertEqual(popen.call_args.args[0][-2:],['--job-id',str(job.pk)])

    @patch('knowledge.workbench_documents.subprocess.Popen')
    def test_board_cannot_start_foreign_pending(self,popen):
        self.client.force_login(self.board)
        page=self.client.get(reverse('documents'))
        self.assertEqual(page.context['eligible_count'],0)
        self.client.post(reverse('documents_start'))
        self.assertFalse(popen.called);self.assertFalse(IndexingJob.objects.exists())

    @patch('knowledge.management.commands.process_rag_queue.index_document')
    def test_worker_scope(self,index):
        def finish(doc):
            Document.objects.filter(pk=doc.pk).update(status='ready')
        index.side_effect=finish
        for user,expected in [(self.it,{self.doc.pk}),(self.admin,{self.foreign.pk})]:
            job=IndexingJob.objects.create(owner=user,acl_scope=scope_token(user))
            call_command('process_rag_queue',owner=user.pk,job_id=job.pk,stdout=StringIO())
            self.assertEqual({a.args[0].pk for a in index.call_args_list},expected)
            job.refresh_from_db();self.assertEqual(job.status,'completed');index.reset_mock()
        self.unassigned.refresh_from_db();self.assertEqual(self.unassigned.status,'pending')

    @patch('knowledge.management.commands.process_rag_queue.index_document')
    def test_worker_rechecks_scope(self,index):
        job=IndexingJob.objects.create(owner=self.it,acl_scope=scope_token(self.it))
        self.it.groups.clear()
        with self.assertRaises(CommandError):
            call_command('process_rag_queue',owner=self.it.pk,job_id=job.pk,stdout=StringIO())
        self.assertFalse(index.called);job.refresh_from_db();self.assertEqual(job.status,'failed')

    @patch('knowledge.workbench_documents.subprocess.Popen')
    def test_admin_retry_and_denied_retry(self,popen):
        self.doc.status='failed';self.doc.save(update_fields=['status'])
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(reverse('documents_retry',args=[self.doc.pk])).status_code,404)
        self.client.force_login(self.admin)
        self.client.post(reverse('documents_retry',args=[self.doc.pk]))
        self.assertEqual(popen.call_args.args[0][-2:],['--document-id',str(self.doc.pk)])
        self.doc.refresh_from_db();self.assertEqual(self.doc.status,'pending')

    @patch('knowledge.workbench_documents.subprocess.Popen',side_effect=OSError('start'))
    def test_launch_failure_keeps_pending(self,popen):
        self.client.force_login(self.admin);self.client.post(reverse('documents_start'))
        self.doc.refresh_from_db();self.assertEqual(self.doc.status,'pending')
        self.assertEqual(IndexingJob.objects.get().status,'failed')

    @patch('knowledge.workbench_documents.subprocess.Popen')
    def test_stale_queued_recovers_running_only_warns(self,popen):
        self.client.force_login(self.admin)
        job=IndexingJob.objects.create(owner=self.admin,acl_scope=scope_token(self.admin))
        IndexingJob.objects.filter(pk=job.pk).update(created_at=timezone.now()-timedelta(minutes=3))
        self.client.post(reverse('documents_start'))
        job.refresh_from_db();self.assertEqual(job.status,'failed')
        active=IndexingJob.objects.get(status='queued')
        IndexingJob.objects.filter(pk=active.pk).update(status='running',started_at=timezone.now()-timedelta(minutes=31))
        page=self.client.get(reverse('documents'));self.assertTrue(page.context['old_running'])
        self.client.post(reverse('documents_start'));self.assertEqual(popen.call_count,1)
        active.refresh_from_db();self.assertEqual(active.status,'running')

    def test_real_gate_still_blocks(self):
        # No KnowledgeReview exists; do not mock index_document or check_index.
        job=IndexingJob.objects.create(owner=self.admin,acl_scope=scope_token(self.admin),limit=1)
        call_command('process_rag_queue',owner=self.admin.pk,job_id=job.pk,document_id=self.doc.pk,stdout=StringIO(),stderr=StringIO())
        self.doc.refresh_from_db();job.refresh_from_db()
        self.assertEqual(self.doc.status,'review');self.assertEqual(job.failed_count,1)
        self.assertFalse(self.doc.chunks.exists())


class AutoApprovalTests(TestCase):
    setUp=fixture.KnowledgeReviewTests.setUp

    @patch('knowledge.workbench_documents.subprocess.Popen')
    @patch('knowledge.review_views.analyze')
    def test_auto_starts_after_commit(self,analyze,popen):
        from .models import KnowledgeReview
        text='verified';h=digest(text)
        r=KnowledgeReview.objects.create(document=self.doc,source_hash=file_hash(self.doc),original='Example procedure',draft=text,report=self.report,validated_hash=h)
        cfg=KnowledgeReviewConfiguration.objects.get(pk=1);cfg.indexing_mode='auto';cfg.save()
        analyze.return_value=self.report
        self.client.force_login(self.user)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.client.post(reverse('review_document',args=[self.doc.pk]),{'action':'approve','revision':r.updated_at.isoformat(),'consent':'yes'})
            self.assertFalse(popen.called)
        self.assertTrue(callbacks);self.assertEqual(popen.call_count,1)
        self.assertEqual(popen.call_args.args[0][-2:],['--document-id',str(self.doc.pk)])
        self.doc.refresh_from_db();self.assertEqual(self.doc.status,'pending')

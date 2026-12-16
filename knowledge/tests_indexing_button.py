from django.contrib.auth.models import Group
from .department_acl import scope_token
"""Regresje przycisku indeksowania: uprawnienia, POST, kolejka, worker."""
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from knowledge.models import Document, IndexingJob


class IndexingButtonTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='worker_a', password='Pass123!a')
        self.other = User.objects.create_user(username='worker_b', password='Pass123!b')
        it, _ = Group.objects.get_or_create(name="IT")
        self.user.groups.add(it)
        self.other.groups.add(it)
        self.doc = Document.objects.create(
            owner=self.user, department=it, filename='helpdesk.txt', file='documents/helpdesk.txt', status='pending'
        )
        self.other_doc = Document.objects.create(
            owner=self.other, department=it, filename='private.txt', file='documents/private.txt', status='pending'
        )
        self.client.force_login(self.user)

    def test_requires_post_and_authentication(self):
        self.assertEqual(self.client.get('/indexing/start/').status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post('/indexing/start/').status_code, 302)

    @patch('subprocess.Popen')
    def test_start_creates_job_for_current_user(self, popen):
        response = self.client.post('/indexing/start/')
        self.assertEqual(response.status_code, 302)
        job = IndexingJob.objects.get(owner=self.user)
        args = popen.call_args.args[0]
        self.assertEqual(args[2:6], ['process_rag_queue', '--limit', '10', '--owner'])
        self.assertEqual(args[6:], [str(self.user.pk), '--job-id', str(job.pk)])
        self.assertFalse(job.retry_failed)
        self.assertEqual(IndexingJob.objects.filter(owner=self.other).count(), 0)

    @patch('subprocess.Popen')
    def test_duplicate_click_does_not_spawn_again(self, popen):
        self.client.post('/indexing/start/')
        self.client.post('/indexing/start/')
        self.assertEqual(popen.call_count, 1)
        self.assertEqual(IndexingJob.objects.filter(owner=self.user).count(), 1)

    @patch('subprocess.Popen')
    def test_failed_documents_opt_in(self, popen):
        self.doc.status = 'failed'
        self.doc.save(update_fields=['status'])
        self.client.post('/indexing/start/')
        self.assertEqual(IndexingJob.objects.count(), 0)
        self.client.post('/indexing/start/', {'retry_failed': 'on'})
        job = IndexingJob.objects.get(owner=self.user)
        self.assertTrue(job.retry_failed)

    def test_status_isolated(self):
        IndexingJob.objects.create(owner=self.other, acl_scope=scope_token(self.other), status='failed', output='tajny komunikat')
        response = self.client.get('/indexing/status/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('tajny', response.content.decode())

    @patch('knowledge.management.commands.process_rag_queue.index_document')
    def test_worker_updates_status_and_only_own_docs(self, mocked_index):
        def index_ok(document):
            Document.objects.filter(pk=document.pk).update(status='ready', chunk_count=2)
            document.chunk_count = 2
        mocked_index.side_effect = index_ok
        job = IndexingJob.objects.create(owner=self.user, acl_scope=scope_token(self.user))
        call_command('process_rag_queue', '--owner', str(self.user.pk), '--job-id', str(job.pk))
        job.refresh_from_db()
        self.doc.refresh_from_db()
        self.other_doc.refresh_from_db()
        self.assertEqual(job.status, 'completed')
        self.assertEqual(job.succeeded, 1)
        self.assertEqual(self.doc.status, 'ready')
        self.assertEqual(self.other_doc.status, 'pending')

    @patch('knowledge.management.commands.process_rag_queue.index_document')
    def test_worker_retries_failed_documents_only_when_requested(self, mocked_index):
        self.doc.status = 'failed'
        self.doc.save(update_fields=['status'])
        mocked_index.side_effect = lambda document: Document.objects.filter(pk=document.pk).update(status='ready')
        job = IndexingJob.objects.create(owner=self.user, acl_scope=scope_token(self.user), retry_failed=True)
        call_command('process_rag_queue', '--owner', str(self.user.pk), '--job-id', str(job.pk))
        self.doc.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual(self.doc.status, 'ready')
        self.assertEqual(job.succeeded, 1)

    @patch('subprocess.Popen', side_effect=OSError('start failed'))
    def test_launch_failure_marks_job_failed(self, popen):
        response = self.client.post('/indexing/start/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(IndexingJob.objects.get(owner=self.user).status, 'failed')

    @patch('knowledge.management.commands.process_rag_queue.index_document')
    def test_retry_respects_batch_and_owner(self, index):
        extra = Document.objects.create(owner=self.user, department=self.doc.department,
            filename='extra.txt', status='failed', error='retained')
        Document.objects.filter(pk__in=[self.doc.pk, self.other_doc.pk]).update(status='failed')
        job = IndexingJob.objects.create(owner=self.user, acl_scope=scope_token(self.user),
                                         limit=1, retry_failed=True)
        index.side_effect = lambda doc: Document.objects.filter(pk=doc.pk).update(status='ready')
        call_command('process_rag_queue', owner=self.user.pk, job_id=job.pk)
        index.assert_called_once()
        self.assertEqual(index.call_args.args[0].pk, self.doc.pk)
        extra.refresh_from_db()
        self.other_doc.refresh_from_db()
        self.assertEqual((extra.status, extra.error), ('failed', 'retained'))
        self.assertEqual(self.other_doc.status, 'failed')

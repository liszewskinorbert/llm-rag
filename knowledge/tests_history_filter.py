from .department_acl import scope_token
from django.contrib.auth import get_user_model
from django.test import TestCase
from .models import QueryLog


class HistoryFilterTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('history_filter_owner', password='Password123!')
        self.other = get_user_model().objects.create_user('history_filter_other', password='Password123!')
        self.client.force_login(self.user)
        self.pending = QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question='Pytanie do oceny', answer='A', model_name='test')
        self.rated = QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question='Pytanie ocenione', answer='B', model_name='test', feedback='good')
        QueryLog.objects.create(owner=self.other, acl_scope=scope_token(self.other), question='Tajne pytanie innego', model_name='test')

    def test_default_shows_only_pending(self):
        response = self.client.get('/history/')
        self.assertContains(response, 'Pytanie do oceny')
        self.assertNotContains(response, 'Pytanie ocenione')
        self.assertNotContains(response, 'Tajne pytanie innego')

    def test_rated_view(self):
        response = self.client.get('/history/?status=rated')
        self.assertContains(response, 'Pytanie ocenione')
        self.assertNotContains(response, 'Pytanie do oceny')

    def test_all_view_prioritizes_pending(self):
        response = self.client.get('/history/?status=all')
        self.assertEqual([q.pk for q in response.context['queries']], [self.pending.pk, self.rated.pk])

    def test_feedback_disappears_after_submission(self):
        response = self.client.post(f'/feedback/{self.pending.pk}/', {'feedback': 'bad'})
        self.assertRedirects(response, '/history/')
        self.assertNotContains(self.client.get('/history/'), 'Pytanie do oceny')
        self.assertContains(self.client.get('/history/?status=rated'), 'Pytanie do oceny')
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.feedback, 'bad')

    def test_dedup_before_tab_filter(self):
        QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question=' Pytanie   do oceny ', answer='Nowsza', model_name='test', feedback='good')
        self.assertNotContains(self.client.get('/history/'), 'Pytanie do oceny')
        self.assertContains(self.client.get('/history/?status=rated'), 'Nowsza')

    def test_invalid_filter_defaults_to_pending(self):
        response = self.client.get('/history/?status=undefined')
        self.assertEqual(response.context['history_status'], 'pending')

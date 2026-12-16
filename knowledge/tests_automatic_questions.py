from unittest.mock import patch
from django.test import TestCase
from . import tests_review_convergence as fixture
from . import review_convergence as c
from .knowledge_review import blocked

class AutomaticQuestionTests(TestCase):
    setUp=fixture.ConvergenceTests.setUp
    make_review=fixture.ConvergenceTests.make_review

    def submit(self,r,**overrides):
        data={'action':'auto_resolve_questions','revision':r.updated_at.isoformat(),'consent':'yes','confirmed':'yes'}
        data.update(overrides)
        self.client.force_login(self.user)
        return self.client.post(f'/documents/{self.doc.pk}/review/',data)

    def checks(self,status='resolved',evidence='Scope is AD.'):
        return {'checks':[{'id':'Q0001','status':status,'evidence':evidence,'reason':'Scope review'}]}

    @patch('knowledge.review_views.cloud')
    @patch('knowledge.review_views.analyze')
    def test_close_without_embeddings_or_queue(self,analyze,cloud):
        r=self.make_review();draft=r.draft;status=self.doc.status
        cloud.side_effect=[self.checks(),self.checks()]
        response=self.submit(r);self.assertEqual(response.status_code,302)
        r.refresh_from_db();self.doc.refresh_from_db()
        self.assertFalse(blocked(r.report));self.assertEqual(r.draft,draft);self.assertEqual(self.doc.status,status)
        self.assertEqual(r.approved_hash,'');self.assertEqual(cloud.call_count,2);analyze.assert_not_called()
        self.assertEqual(r.history[-1]['action'],'auto_resolve_questions')

    @patch('knowledge.review_views.cloud')
    def test_conflict_is_retained(self,cloud):
        r=self.make_review();r.report['comparisons']=[{'id':99,'classification':'CONTRADICTION'}];r.save()
        cloud.side_effect=[self.checks(),self.checks()];self.submit(r);r.refresh_from_db()
        self.assertEqual(r.report['missing'],[]);self.assertTrue(blocked(r.report))

    @patch('knowledge.review_views.cloud')
    def test_missing_consent_or_stale_revision(self,cloud):
        r=self.make_review();self.submit(r,consent='');self.submit(r,revision='stale');self.submit(r,confirmed='')
        cloud.assert_not_called();r.refresh_from_db();self.assertTrue(blocked(r.report))

    @patch('knowledge.review_views.cloud')
    def test_second_check_rejects(self,cloud):
        r=self.make_review();cloud.side_effect=[self.checks(),self.checks('conflict')];self.submit(r);r.refresh_from_db()
        self.assertTrue(blocked(r.report));self.assertEqual(c.state(r.report)['issues'][0]['status'],'open')

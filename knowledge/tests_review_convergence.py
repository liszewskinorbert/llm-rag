from unittest.mock import patch
from django.test import TestCase
from django.core.exceptions import ValidationError
from . import tests_knowledge_review as fixture
from .models import KnowledgeReview, KnowledgeReviewConfiguration
from .knowledge_review import analyze, blocked, digest, file_hash
from . import review_convergence as c

class ConvergenceTests(TestCase):
    setUp=fixture.KnowledgeReviewTests.setUp

    def make_review(self):
        text='Example procedure. Scope is AD.'
        issue={'label':'Scope','question':'What scope?','reason':'Scope required','critical':True,'suggestion':''}
        report=c.attach(self.report,c.state({'missing':[issue]}))
        return KnowledgeReview.objects.create(document=self.doc,source_hash=file_hash(self.doc),original='Example procedure',draft=text,report=report,validated_hash=digest(text))

    @patch('knowledge.knowledge_review.candidates',return_value=([],[]))
    @patch('knowledge.knowledge_review.cloud')
    def test_targeted_then_no_repeat(self,cloud,candidates):
        r=self.make_review()
        cloud.return_value={**self.report,'checks':[{'id':'Q0001','status':'resolved','evidence':'Scope is AD.','reason':'Present'}]}
        report=analyze(self.doc,self.user,r.draft)
        self.assertFalse(blocked(report));r.report=report;r.save()
        cloud.return_value={**self.report,'checks':[],'missing':[{'label':'Other','question':'Other?','reason':'Optional','critical':True,'suggestion':''}]}
        report=analyze(self.doc,self.user,r.draft)
        self.assertFalse(blocked(report));self.assertEqual(len(report['review_state']['issues']),1)

    def test_limit_server_side(self):
        r=self.make_review();st=c.state(r.report);st['cycles']=3;r.report=c.attach(r.report,st);r.save()
        KnowledgeReviewConfiguration.objects.update_or_create(pk=1,defaults={'max_auto_cycles':3})
        self.client.force_login(self.user)
        with patch('knowledge.review_views.cloud') as cloud:
            self.client.post(f'/documents/{self.doc.pk}/review/',{'action':'cleanup','revision':r.updated_at.isoformat(),'consent':'yes','draft':r.draft})
            cloud.assert_not_called()
        r.refresh_from_db();self.assertEqual(r.report['review_state']['cycles'],3)

    def test_nonadmin_cannot_resolve(self):
        r=self.make_review();self.client.force_login(self.user)
        resp=self.client.post(f'/documents/{self.doc.pk}/review/',{'action':'resolve_question','revision':r.updated_at.isoformat(),'confirmed':'yes','issue_id':'Q0001','evidence':'Scope is AD.','explanation':'Explicit'})
        self.assertEqual(resp.status_code,403)
        r.refresh_from_db();self.assertTrue(blocked(r.report))

    def test_admin_resolve_keeps_conflict(self):
        r=self.make_review();r.report['comparisons']=[{'id':99,'classification':'CONTRADICTION'}];r.save()
        self.user.is_superuser=True;self.user.is_staff=True;self.user.save();self.client.force_login(self.user)
        resp=self.client.post(f'/documents/{self.doc.pk}/review/',{'action':'resolve_question','revision':r.updated_at.isoformat(),'confirmed':'yes','issue_id':'Q0001','evidence':'Scope is AD.','explanation':'Explicit'})
        self.assertEqual(resp.status_code,302);r.refresh_from_db()
        self.assertEqual(r.report['missing'],[]);self.assertTrue(blocked(r.report))

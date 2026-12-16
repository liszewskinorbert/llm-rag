from unittest.mock import patch
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError, PermissionDenied
from tempfile import TemporaryDirectory
from .models import Document, KnowledgeReview
from .knowledge_review import digest, canonical, blocked, check_index, file_hash, policy, screen, analyze

class KnowledgeReviewTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.settings=override_settings(MEDIA_ROOT=self.tmp.name,KQG_CLOUD_DEPARTMENTS=('IT',)); self.settings.enable(); self.addCleanup(self.settings.disable)
        self.user=get_user_model().objects.create_user(username='reviewer',password='test-pass')
        self.group=Group.objects.get_or_create(name='IT')[0]; self.user.groups.add(self.group)
        self.doc=Document(owner=self.user,department=self.group,filename='test.txt',status='review')
        self.doc.file.save('test.txt',ContentFile(b'Example procedure'),save=False); self.doc.save()
        self.report={'kind':'procedure','summary':'OK','present':['Example'],'missing':[],'comparisons':[],'exact_ids':[]}
    def test_normalization(self):
        self.assertEqual(canonical(' A\n B '),canonical('a b'))
    def test_gate_requires_review(self):
        with self.assertRaises(ValidationError): check_index(self.doc)
    def test_approved_revision(self):
        h=digest('verified')
        review=KnowledgeReview.objects.create(document=self.doc,source_hash=file_hash(self.doc),original='Example procedure',draft='verified',report=self.report,approved_hash=h,validated_hash=h)
        self.assertEqual(check_index(self.doc).pk,review.pk)
        review.draft='changed'; review.save()
        with self.assertRaises(ValidationError): check_index(self.doc)
    def test_blocking_classifications(self):
        for kind in ('SEMANTIC_DUPLICATE','CONTRADICTION','UNCERTAIN','PARTIAL_OVERLAP','NEW_VERSION'):
            self.assertTrue(blocked({**self.report,'comparisons':[{'classification':kind}]}))
        self.assertTrue(blocked({**self.report,'missing':[{'critical':True}]}))
        self.assertTrue(blocked({**self.report,'exact_ids':[1]}))
        self.assertFalse(blocked(self.report))
    def test_policy(self):
        policy(self.doc,self.user)
        other=get_user_model().objects.create_user(username='other')
        with self.assertRaises(PermissionDenied): policy(self.doc,other)
        with override_settings(KQG_CLOUD_DEPARTMENTS=()):
            with self.assertRaises(PermissionDenied): policy(self.doc,self.user)
    def test_secret_screen(self):
        with self.assertRaises(ValidationError): screen('password: secret123')
    @patch('knowledge.knowledge_review.candidates',return_value=([],[]))
    @patch('knowledge.knowledge_review.cloud')
    def test_analysis_mock(self,cloud,candidates):
        cloud.return_value=self.report.copy()
        self.assertFalse(blocked(analyze(self.doc,self.user,'Example procedure')))
        cloud.return_value={'kind':'invalid'}
        with self.assertRaises(ValidationError): analyze(self.doc,self.user,'Example procedure')
    def test_review_page(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/documents/%s/review/'%self.doc.pk).status_code,200)
        self.client.post('/documents/%s/review/'%self.doc.pk,{'action':'analyze'})
        self.assertFalse(KnowledgeReview.objects.filter(document=self.doc).exists())

from unittest.mock import patch
from django.test import TestCase
from django.core.exceptions import ValidationError
from django.db import transaction
from . import tests_knowledge_review as fixture
from .models import Document, KnowledgeReview
from . import conflict_resolution as r
from .knowledge_review import digest, file_hash, blocked, check_index

# Reuse existing fixture without inheriting its test methods.
class ConflictTests(TestCase):
    setUp=fixture.KnowledgeReviewTests.setUp

    def setUpRelated(self):
        other=Document.objects.create(owner=self.user,department=self.group,filename='related.txt',status='ready',normalized_text='Different procedure',index_revision=1)
        key=str(other.pk)
        report=r.stamp({**self.report,'comparisons':[{'id':other.pk,'classification':'PARTIAL_OVERLAP','reason':'shared term'}]},'verified',{key:r.fingerprint(other)})
        review=KnowledgeReview.objects.create(document=self.doc,source_hash=file_hash(self.doc),original='Example procedure',draft='verified',report=report,validated_hash=digest('verified'))
        return other,review,key

    def test_keep_and_repeat_analysis(self):
        other,review,key=self.setUpRelated();self.client.force_login(self.user)
        url=f'/documents/{self.doc.pk}/review/'
        response=self.client.post(url,{'action':'keep_related','revision':review.updated_at.isoformat(),'confirmed':'yes','candidate_id':key,'explanation':'Different purposes'})
        self.assertEqual(response.status_code,302);review.refresh_from_db()
        self.assertFalse(blocked(review.report));self.assertEqual(review.report['resolutions'][key]['user_id'],self.user.pk)
        repeated=r.stamp(review.report,review.draft,{key:r.fingerprint(other)},review.report)
        self.assertFalse(blocked(repeated))
        with patch('knowledge.review_views.analyze',return_value=repeated):
            self.client.post(url,{'action':'approve','revision':review.updated_at.isoformat(),'consent':'yes'})
        self.doc.refresh_from_db();self.assertEqual(self.doc.status,'pending');self.assertEqual(check_index(self.doc).pk,review.pk)

    def test_keep_stale_and_conflict(self):
        other,review,key=self.setUpRelated();report=review.report
        report['resolutions'][key]={'action':'keep','draft_hash':digest(review.draft),'candidate_version':r.fingerprint(other),'classification':'PARTIAL_OVERLAP'}
        self.assertFalse(blocked(report))
        changed=r.stamp(report,'changed',{key:r.fingerprint(other)},report);self.assertTrue(blocked(changed))
        other.index_revision+=1;other.save()
        with self.assertRaises(ValidationError):r.assert_fresh(self.doc,report)
        new={**report,'comparisons':[{'id':other.pk,'classification':'CONTRADICTION'}]}
        self.assertTrue(blocked(new))
        self.assertTrue(blocked({**report,'exact_ids':[other.pk]}))

    def test_merge_preview_and_retirement(self):
        other,review,key=self.setUpRelated();self.client.force_login(self.user)
        url=f'/documents/{self.doc.pk}/review/'
        merged='verified plus Different procedure'
        report=r.stamp(review.report,merged,{key:r.fingerprint(other)})
        with patch('knowledge.review_views.cloud',side_effect=[{'markdown':merged},{'complete':True,'reason':'Both preserved'}]),patch('knowledge.review_views.analyze',return_value=report):
            response=self.client.post(url,{'action':'merge_related','revision':review.updated_at.isoformat(),'confirmed':'yes','consent':'yes','candidate_id':key})
        self.assertEqual(response.status_code,302);review.refresh_from_db();other.refresh_from_db()
        self.assertEqual(review.draft,merged);self.assertFalse(blocked(review.report));self.assertEqual(other.status,'ready')
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                r.retire_merged(self.doc,review.report);raise RuntimeError('simulate rollback')
        other.refresh_from_db();self.assertEqual(other.status,'ready')
        with transaction.atomic():r.retire_merged(self.doc,review.report)
        other.refresh_from_db();self.assertEqual(other.status,'superseded');self.assertEqual(other.normalized_text,'Different procedure')

    def test_reject_merge_without_coverage(self):
        other,review,key=self.setUpRelated();self.client.force_login(self.user)
        with patch('knowledge.review_views.cloud',side_effect=[{'markdown':'incomplete'},{'complete':False,'reason':'Missing facts'}]):
            self.client.post(f'/documents/{self.doc.pk}/review/',{'action':'merge_related','revision':review.updated_at.isoformat(),'confirmed':'yes','consent':'yes','candidate_id':key})
        review.refresh_from_db();other.refresh_from_db();self.assertEqual(review.draft,'verified');self.assertEqual(other.status,'ready')

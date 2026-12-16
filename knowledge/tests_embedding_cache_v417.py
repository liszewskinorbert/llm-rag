from types import SimpleNamespace
from unittest.mock import patch, Mock
from django.test import TestCase, override_settings
from .models import EmbeddingCacheEntry
from .embedding_cache import document_embeddings, local_signature
from .ai_providers import AIProviderError


class EmbeddingCacheTests(TestCase):
    def setUp(self):
        self.doc=SimpleNamespace(department_id=1,owner_id=2)
        self.generate=Mock(side_effect=lambda texts:[[float(len(t)),1.] for t in texts])

    @patch('knowledge.embedding_cache.local_signature',return_value='a'*64)
    def test_persistent_and_incremental(self, sig):
        self.assertEqual(document_embeddings(self.doc,['aaa','bb'],self.generate),[[3.,1.],[2.,1.]])
        self.generate.reset_mock()
        document_embeddings(self.doc,['aaa','bb','new'],self.generate)
        self.generate.assert_called_once_with(['new']);self.assertEqual(EmbeddingCacheEntry.objects.count(),3)

    @patch('knowledge.embedding_cache.local_signature',return_value='a'*64)
    def test_scope(self,sig):
        document_embeddings(self.doc,['aaa'],self.generate)
        self.doc.department_id=2
        document_embeddings(self.doc,['aaa'],self.generate)
        self.assertEqual(self.generate.call_count,2)

    @patch('knowledge.embedding_cache.local_signature',side_effect=['a'*64,'b'*64])
    def test_model_changed(self,sig):
        with self.assertRaises(AIProviderError):document_embeddings(self.doc,['aaa'],self.generate)
        self.assertFalse(EmbeddingCacheEntry.objects.exists())

    @patch('knowledge.embedding_cache.local_signature',return_value=None)
    def test_cloud_or_unknown_bypass(self,sig):
        document_embeddings(self.doc,['aaa'],self.generate)
        document_embeddings(self.doc,['aaa'],self.generate)
        self.assertEqual(self.generate.call_count,2);self.assertFalse(EmbeddingCacheEntry.objects.exists())

    @override_settings(RAG_EMBED_CACHE_ENABLED=False)
    @patch('knowledge.embedding_cache.local_signature')
    def test_disabled(self,sig):
        document_embeddings(self.doc,['aaa'],self.generate);sig.assert_not_called()
        self.assertFalse(EmbeddingCacheEntry.objects.exists())

    @patch('knowledge.embedding_cache.ai._ensure_enabled')
    @patch('knowledge.embedding_cache.ai.current_config')
    @patch('knowledge.embedding_cache.requests.get')
    def test_signature_options_digest(self,get,cfg,enabled):
        cfg.return_value=SimpleNamespace(embedding_provider='ollama',ollama_embed_model='qwen3-embedding:0.6b',ollama_url='http://127.0.0.1:11434',ollama_embed_extra={})
        get.return_value.status_code=200;get.return_value.json.return_value={'models':[{'name':'qwen3-embedding:0.6b','digest':'digest-a'}]}
        a=local_signature();self.assertIsNotNone(a)
        cfg.return_value.ollama_embed_extra={'num_ctx':2048};b=local_signature();self.assertNotEqual(a,b)
        get.return_value.json.return_value['models'][0]['digest']='digest-b';self.assertNotEqual(b,local_signature())


class CandidateCacheTests(TestCase):
    from . import tests_knowledge_review as fixture
    setUp = fixture.KnowledgeReviewTests.setUp

    @patch('knowledge.embedding_cache.local_signature', return_value='a'*64)
    @patch('knowledge.knowledge_review.current_config', return_value=None)
    @patch('knowledge.knowledge_review.embeddings')
    def test_candidate_reuses_vectors_and_respects_department(self, generate, config, sig):
        from django.contrib.auth.models import Group
        from .models import Document, Chunk
        from .knowledge_review import candidates
        generate.side_effect=lambda texts:[[float(len(t)),1.] for t in texts]
        other=Document.objects.create(owner=self.user,department=self.group,filename='same-dept.txt',status='ready')
        Chunk.objects.create(document=other,position=0,text='Authorized text',vector=[9.,1.])
        hidden=Document.objects.create(owner=self.user,department=Group.objects.create(name='Other cache test'),filename='other.txt',status='ready')
        Chunk.objects.create(document=hidden,position=0,text='Hidden text',vector=[9.,1.])
        with override_settings(OLLAMA_URL='http://127.0.0.1:11434'):
            first=candidates(self.doc,self.user,'New procedure')
            self.assertEqual({x['id'] for x in first[0]},{other.pk})
            self.assertNotIn('Hidden text', [t for call in generate.call_args_list for t in call.args[0]])
            generate.reset_mock()
            self.assertEqual(first,candidates(self.doc,self.user,'New procedure'))
            generate.assert_not_called()

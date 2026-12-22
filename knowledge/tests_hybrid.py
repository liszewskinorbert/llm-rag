from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from .models import AIConfiguration, SharedCloudAIConfiguration
from .ai_providers import (ai_scope, llm_identifier, embedding_identifier,
                            embeddings, answer, AIProviderError, configuration_signature)


class HybridOpenAIWithLocalEmbeddingsTests(TestCase):
    def setUp(self):
        U = get_user_model()
        self.owner = U.objects.create_superuser('owner_hybrid', 'owner@example.test', 'Example123456!')
        self.other = U.objects.create_superuser('other_hybrid', 'other@example.test', 'Example123456!')
        self.local = AIConfiguration.objects.create(
            pk=1, owner=self.owner, owner_uses_local=False,
            ollama_url='http://127.0.0.1:11434', ollama_embed_model='qwen3-embedding:0.6b',
        )
        self.cloud = SharedCloudAIConfiguration.objects.create(
            pk=1, llm_provider='openai', embedding_provider='ollama',
            openai_chat_model='gpt-5.4-mini',
        )

    def test_independent_providers_and_existing_embedding_identifier(self):
        with ai_scope(self.owner):
            self.assertEqual(llm_identifier(), 'openai:gpt-5.4-mini')
            self.assertEqual(embedding_identifier(), 'qwen3-embedding:0.6b')
        with ai_scope(self.other):
            self.assertEqual(embedding_identifier(), 'qwen3-embedding:0.6b')

    @patch('knowledge.ai_providers.requests.post')
    def test_embedding_request_goes_to_ollama(self, post):
        post.return_value.json.return_value = {'embeddings': [[0.1, 0.2]]}
        post.return_value.raise_for_status.return_value = None
        with ai_scope(self.other):
            result = embeddings(['test'])
        self.assertEqual(result, [[0.1, 0.2]])
        self.assertEqual(post.call_args.args[0], 'http://127.0.0.1:11434/api/embed')
        self.assertEqual(post.call_args.kwargs['json']['model'], 'qwen3-embedding:0.6b')

    @patch('knowledge.ai_providers._request', return_value={
        'output':[{'type':'message','content':[{'type':'output_text','text':'Odpowiedź [1]'}]}]})
    @patch('knowledge.ai_providers.decrypt_secret', return_value='sk-test')
    def test_answer_goes_to_openai(self, decrypt, request):
        with ai_scope(self.other):
            self.assertEqual(answer('Pytanie', '[1] Fragment'), 'Odpowiedź [1]')
        self.assertEqual(request.call_args.args[0], 'https://api.openai.com/v1/responses')
        self.assertEqual(request.call_args.args[2]['model'], 'gpt-5.4-mini')

    def test_local_revision_invalidates_hybrid_cache(self):
        with ai_scope(self.other):
            before = configuration_signature()
        self.local.ollama_embed_model = 'changed:0.6b'
        self.local.save()
        with ai_scope(self.other):
            self.assertNotEqual(before, configuration_signature())

    def test_inactive_local_embedding_is_unavailable(self):
        self.local.is_active = False
        self.local.save()
        with ai_scope(self.other), self.assertRaises(AIProviderError):
            embedding_identifier()

    @patch("knowledge.ai_providers.current_config")
    def test_api_embedding_identifier_includes_model_options(self, config):
        config.return_value = self.cloud
        self.cloud.embedding_provider = "openai"
        self.cloud.embedding_api_extra = {"dimensions": 256}
        first = embedding_identifier()
        self.cloud.embedding_api_extra = {"dimensions": 512}
        self.assertNotEqual(first, embedding_identifier())

    @patch("knowledge.ai_providers.requests.post")
    def test_ollama_rejects_redirects_without_sending_the_prompt_onward(self, post):
        post.return_value.status_code = 307
        with ai_scope(self.other), self.assertRaisesMessage(AIProviderError, "przekierowania"):
            embeddings(["test"])
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        post.return_value.json.assert_not_called()

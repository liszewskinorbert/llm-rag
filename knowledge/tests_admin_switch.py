"""Regresje lokalnych parametrów i rozdzielenia chmury (v4.11)."""
from unittest.mock import Mock, patch
from django.test import TestCase
from .models import AIConfiguration, SharedCloudAIConfiguration
from .ai_providers import answer, embeddings, ai_scope, llm_identifier
from django.contrib.auth import get_user_model

class ProviderSwitchTests(TestCase):
    def setUp(self):
        self.config=AIConfiguration.objects.create(pk=1)
        self.user=get_user_model().objects.create_superuser('switch_admin','switch@example.test','Secret123456!')
        self.config.owner=self.user
        self.config.save(update_fields=['owner'])

    @patch('knowledge.ai_providers.requests.post')
    def test_saved_local_values_are_sent_to_ollama(self,post):
        self.config.ollama_temperature=.22
        self.config.ollama_repeat_penalty=1.27
        self.config.ollama_num_predict=123
        self.config.ollama_num_ctx=1024
        self.config.ollama_chat_extra={'num_thread':3}
        self.config.save()
        post.return_value=Mock(status_code=200)
        post.return_value.json.return_value={'message':{'content':'Odpowiedź [1]'}}
        with ai_scope(self.user):
            self.assertEqual(answer('Pytanie','[1] Fragment'),'Odpowiedź [1]')
        opts=post.call_args.kwargs['json']['options']
        self.assertEqual(opts['temperature'],.22)
        self.assertEqual(opts['repeat_penalty'],1.27)
        self.assertEqual(opts['num_ctx'],1024)
        self.assertEqual(opts['num_thread'],3)

    @patch('knowledge.ai_providers.requests.post')
    @patch.dict('os.environ', RAG_GPU_PROFILE='')
    def test_local_embedding_does_not_inherit_chat_options(self,post):
        self.config.ollama_embed_extra={'num_thread':2}
        self.config.save()
        post.return_value=Mock(status_code=200)
        post.return_value.json.return_value={'embeddings':[[.1,.2]]}
        with ai_scope(self.user):
            self.assertEqual(embeddings(['Tekst']),[[.1,.2]])
        payload=post.call_args.kwargs['json']
        self.assertEqual(payload['options'],{'num_thread':2})
        self.assertNotIn('temperature',payload['options'])

    def test_cloud_profile_is_independent(self):
        SharedCloudAIConfiguration.objects.create(pk=1,openai_chat_model='gpt-4.1-mini')
        self.config.owner_uses_local=False
        self.config.save()
        with ai_scope(self.user):
            self.assertEqual(llm_identifier(),'openai:gpt-4.1-mini')
        self.assertEqual(self.config.ollama_chat_model,'qwen2.5:1.5b')

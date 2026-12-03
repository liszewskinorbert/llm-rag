"""Regresje wspólnej konfiguracji chmurowej i ochrony lokalnej Ollama."""
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.test import TestCase
from django.urls import reverse
from .models import AIConfiguration, SharedCloudAIConfiguration
from .ai_providers import ai_scope, llm_identifier, answer, AIProviderError


class SharedCloudAndPrivateLocalTests(TestCase):
    def setUp(self):
        U=get_user_model()
        self.owner=U.objects.create_superuser('local_owner','local@demo.test','Secret123456!')
        self.other=U.objects.create_superuser('cloud_admin','cloud@demo.test','Secret123456!')
        self.local=AIConfiguration.objects.create(
            pk=1, owner=self.owner, name='Tajemnica produktu',
            change_password_hash=make_password('LocalPassword12345!'),
            ollama_chat_model='qwen2.5:1.5b', ollama_num_ctx=4096)
        self.cloud=SharedCloudAIConfiguration.objects.create(
            pk=1, name='Wspólne API', llm_provider='openai', embedding_provider='openai',
            openai_chat_model='gpt-4.1-mini',openai_embed_model='text-embedding-3-small')

    def test_non_owner_cannot_read_local_even_direct_url(self):
        self.client.force_login(self.other)
        for url in (reverse('admin:knowledge_aiconfiguration_change',args=[1]),
                    reverse('admin:knowledge_aiconfiguration_security'),
                    reverse('admin:knowledge_aiconfiguration_test')):
            self.assertIn(self.client.get(url).status_code, (403,404))

    def test_owner_requires_password_to_view_local(self):
        self.client.force_login(self.owner)
        url=reverse('admin:knowledge_aiconfiguration_change',args=[1])
        self.assertRedirects(self.client.get(url),reverse('admin:knowledge_aiconfiguration_security'))
        self.client.post(reverse('admin:knowledge_aiconfiguration_security'),{'action':'unlock','password':'LocalPassword12345!'})
        self.assertEqual(self.client.get(url).status_code,200)
        self.client.post(reverse('admin:knowledge_aiconfiguration_security'),{'action':'lock'})
        self.assertRedirects(self.client.get(url),reverse('admin:knowledge_aiconfiguration_security'))

    def test_any_admin_can_edit_same_shared_cloud_without_password(self):
        url=reverse('admin:knowledge_sharedcloudaiconfiguration_change',args=[1])
        for user in (self.owner,self.other):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code,200)
            self.assertNotContains(self.client.get(url),'ollama_num_ctx')
        self.client.force_login(self.other)
        data={'name':'API wspólne po zmianie', 'is_active':'on',
              'llm_provider':'openai', 'embedding_provider':'openai',
              'openai_chat_model':'gpt-4.1-mini','openai_embed_model':'text-embedding-3-small',
              'compatible_api_base_url':'','compatible_chat_model':'','compatible_embed_model':'',
              'cloud_max_output_tokens':'450','openai_extra':'{}','compatible_extra':'{}',
              'embedding_api_extra':'{}','openai_new_key':'','compatible_new_key':'', '_save':'Save'}
        res=self.client.post(url,data)
        self.cloud.refresh_from_db()
        self.assertEqual(self.cloud.cloud_max_output_tokens,450)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(url),'API wspólne po zmianie')
        self.local.refresh_from_db()
        self.assertEqual(self.local.ollama_num_ctx,4096)

    def test_cloud_is_shared_in_request_context(self):
        with ai_scope(self.other):
            self.assertEqual(llm_identifier(),'openai:gpt-4.1-mini')
        with ai_scope(self.owner):
            self.assertEqual(llm_identifier(),'qwen2.5:1.5b')
        self.local.owner_uses_local=False
        self.local.save()
        with ai_scope(self.owner):
            self.assertEqual(llm_identifier(),'openai:gpt-4.1-mini')

    def test_shared_cloud_disabled_blocks_every_non_local_admin(self):
        self.cloud.is_active=False
        self.cloud.save()
        with ai_scope(self.other), self.assertRaises(AIProviderError):
            answer('test','[1] test')

    def test_database_enforces_one_shared_config(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises((ValueError, IntegrityError)):
            SharedCloudAIConfiguration.objects.create(pk=2)

    @patch('knowledge.ai_providers._request',return_value={'output':[{'type':'message','content':[{'type':'output_text','text':'Odpowiedź [1]'}]}]})
    def test_shared_cloud_answer_uses_same_model(self,request_mock):
        with patch('knowledge.ai_providers.decrypt_secret',return_value='sk-test'),ai_scope(self.other):
            self.assertEqual(answer('Pytanie','[1] Fragment'),'Odpowiedź [1]')
        self.assertEqual(request_mock.call_args.args[2]['model'],'gpt-4.1-mini')

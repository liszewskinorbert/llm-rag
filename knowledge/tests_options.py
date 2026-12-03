from unittest.mock import patch, Mock
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from .models import AIConfiguration
from .ai_options import validate_runtime, ollama_chat_options
from django.core.exceptions import ValidationError
from .ai_providers import answer, embeddings

class AdvancedConfigurationTests(TestCase):
    def setUp(self):
        self.cfg = AIConfiguration.objects.create(pk=1)
        self.admin = get_user_model().objects.create_superuser('advanced_admin','test@example.org','StrongPassword42!')

    def test_repeat_penalty_and_num_ctx_sent_to_ollama(self):
        self.cfg.ollama_repeat_penalty=1.19
        self.cfg.ollama_num_ctx=1024
        self.cfg.ollama_chat_extra={'num_thread':4}
        self.cfg.save()
        with patch('knowledge.ai_providers.requests.post') as post:
            post.return_value=Mock(status_code=200)
            post.return_value.json.return_value={'message':{'content':'Wynik [1]'}}
            self.assertEqual(answer('Pytanie','[1] Tekst'),'Wynik [1]')
            payload=post.call_args.kwargs['json']
            self.assertEqual(payload['options']['repeat_penalty'],1.19)
            self.assertEqual(payload['options']['num_thread'],4)
            self.assertEqual(payload['options']['num_ctx'],1024)

    def test_bad_optional_parameter_rejected(self):
        self.cfg.ollama_chat_extra={'model':'different'}
        with self.assertRaises(ValidationError):validate_runtime(self.cfg)

    def test_local_tab_exists_in_admin(self):
        self.cfg.owner = self.admin
        self.cfg.save(update_fields=['owner'])
        from django.contrib.auth.hashers import make_password
        self.cfg.change_password_hash=make_password('SecretConfig12345!')
        self.cfg.save(update_fields=['change_password_hash'])
        self.client.force_login(self.admin)
        self.client.post(reverse('admin:knowledge_aiconfiguration_security'), {'action':'unlock','password':'SecretConfig12345!'})
        response=self.client.get(reverse('admin:knowledge_aiconfiguration_change',args=[1]))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Chroniona konfiguracja lokalnej Ollama')
        self.assertContains(response,'ollama_repeat_penalty')

    def test_embedding_compatible_uses_independent_model(self):
        self.cfg.embedding_provider='openai_compatible'
        self.cfg.compatible_api_base_url='https://example.com/v1'
        self.cfg.compatible_embed_model='embed-large'
        self.cfg.save()
        with patch('knowledge.ai_providers._public_https_url',return_value='https://example.com/v1'), patch('knowledge.ai_providers.decrypt_secret',return_value='dummy'), patch('knowledge.ai_providers._request',return_value={'data':[{'index':0,'embedding':[1.,2.]}]}) as request:
            vectors=embeddings(['Test'])
        self.assertEqual(vectors,[[1.,2.]])
        self.assertEqual(request.call_args.args[2]['model'],'embed-large')

"""Testy konfiguracji API oraz szyfrowania kluczy (v4.11)."""
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from .models import SharedCloudAIConfiguration, AIConfiguration
from .secret_store import encrypt_secret, decrypt_secret
from .ai_providers import test_configuration, ai_scope

class AdminConfigurationTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_superuser('root_ai','root@example.test','Strong123456!')
        self.other=get_user_model().objects.create_superuser('other_ai','other@example.test','Strong123456!')
        self.profile=SharedCloudAIConfiguration.objects.create(pk=1)

    def test_shared_visibility(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('admin:knowledge_sharedcloudaiconfiguration_change',args=[1])).status_code, 200)

    def test_own_cloud_form(self):
        self.client.force_login(self.admin)
        res=self.client.get(reverse('admin:knowledge_sharedcloudaiconfiguration_change',args=[self.profile.pk]))
        self.assertEqual(res.status_code,200)
        self.assertContains(res,'gpt-4.1-mini')
        self.assertNotContains(res,'ollama_num_ctx')

    def test_secret_encryption(self):
        with TemporaryDirectory() as root:
            with override_settings(AI_SECRET_KEY_FILE=Path(root)/'key'):
                secret=encrypt_secret('sk-dummy-secret')
                self.assertNotIn('sk-dummy-secret',secret)
                self.assertEqual(decrypt_secret(secret),'sk-dummy-secret')

    @patch('knowledge.admin.test_configuration',return_value={
        'llm':'Test',
        'llm_diagnostics':{'provider':'openai','model':'gpt-4.1-mini','response':'Test','wall_ms':10,'parameters':[]},
        'embedding_dimensions':1024,
        'embedding_diagnostics':{'provider':'openai','model':'text-embedding-3-small','dimensions':1024,'wall_ms':12},
    })
    def test_cloud_diagnostics(self,mocked):
        self.client.force_login(self.admin)
        res=self.client.post(reverse('admin:knowledge_sharedcloudaiconfiguration_test'),{'llm':'on','embeddings':'on'})
        self.assertContains(res,'1024')
        mocked.assert_called_once()

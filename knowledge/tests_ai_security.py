"""Ochrona istniejącego pojedynczego lokalnego rekordu."""
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.urls import reverse
from .models import AIConfiguration
from .ai_providers import answer, embeddings, AIProviderError

class AIConfigProtectionTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_superuser('config_root','config@example.org','Strong123456!')
        self.cfg=AIConfiguration.objects.create(pk=1,owner=self.admin,
            change_password_hash=make_password('SecretConfig12345!'))
        self.client.force_login(self.admin)

    def test_singleton(self):
        with self.assertRaises(ValueError):
            AIConfiguration.objects.create(pk=2)
        self.assertEqual(AIConfiguration.objects.count(),1)

    def test_locked_redirects_before_form(self):
        res=self.client.get(reverse('admin:knowledge_aiconfiguration_change',args=[1]))
        self.assertRedirects(res,reverse('admin:knowledge_aiconfiguration_security'))

    def test_unlock_requires_password(self):
        sec=reverse('admin:knowledge_aiconfiguration_security')
        self.client.post(sec,{'action':'unlock','password':'wrong'})
        self.assertNotIn('local_ai_unlock',self.client.session)
        self.client.post(sec,{'action':'unlock','password':'SecretConfig12345!'})
        self.assertIn('local_ai_unlock',self.client.session)

    def test_inactive_blocks_model_requests(self):
        self.cfg.is_active=False
        self.cfg.save()
        with self.assertRaises(AIProviderError):
            answer('Czy działa?','Źródło testowe')
        with self.assertRaises(AIProviderError):
            embeddings(['Test'])

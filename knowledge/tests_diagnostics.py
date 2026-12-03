from unittest.mock import patch, Mock
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .models import AIConfiguration
from .ai_providers import test_configuration, answer


class DetailedDiagnosticsTests(TestCase):
    def setUp(self):
        self.cfg = AIConfiguration.objects.create(
            pk=1, ollama_temperature=0.42, ollama_repeat_penalty=1.31,
            ollama_num_ctx=1024, ollama_num_predict=75,
            ollama_chat_extra={'num_thread': 3},
        )

    @patch('knowledge.ai_providers.requests.post')
    def test_exact_saved_options_sent_and_reported(self, post):
        post.return_value = Mock(status_code=200)
        post.return_value.json.return_value = {
            'message': {'content': 'Hasło to LATARNIA [1].'},
            'total_duration': 2000000000, 'load_duration': 100000000,
            'prompt_eval_duration': 400000000, 'prompt_eval_count': 50,
            'eval_duration': 1000000000, 'eval_count': 20, 'done_reason': 'stop',
        }
        output = test_configuration(test_llm=True, test_embeddings=False)
        diag = output['llm_diagnostics']
        self.assertTrue(diag['passed'])
        self.assertEqual(diag['output_tokens'], 20)
        self.assertEqual(diag['tokens_per_second'], 20.0)
        self.assertEqual(diag['server_total_ms'], 2000)
        opts = post.call_args.kwargs['json']['options']
        self.assertEqual(opts['temperature'], 0.42)
        self.assertEqual(opts['repeat_penalty'], 1.31)
        self.assertEqual(opts['num_ctx'], 1024)
        self.assertEqual(opts['num_predict'], 75)
        self.assertEqual(opts['num_thread'], 3)
        self.assertTrue(all(item['saved'] == item['sent'] for item in diag['parameters']))

    @patch('knowledge.ai_providers.requests.post')
    def test_normal_answer_uses_same_saved_options(self, post):
        post.return_value = Mock(status_code=200)
        post.return_value.json.return_value = {'message': {'content': 'OK'}}
        answer('Pytanie', '[1] Test')
        first = post.call_args.kwargs['json']['options']
        test_configuration(test_llm=True, test_embeddings=False)
        self.assertEqual(first, post.call_args.kwargs['json']['options'])

    @patch('knowledge.ai_providers.requests.post')
    def test_django_admin_renders_diagnostic_table(self, post):
        post.return_value = Mock(status_code=200)
        post.return_value.json.return_value = {'message': {'content': 'LATARNIA'}, 'eval_count': 1}
        user = get_user_model().objects.create_superuser('diagadmin','diag@example.test','Secret123!')
        self.cfg.owner = user
        self.cfg.save(update_fields=['owner'])
        from django.contrib.auth.hashers import make_password
        self.cfg.change_password_hash = make_password('SecretConfig12345!')
        self.cfg.save(update_fields=['change_password_hash'])
        self.client.force_login(user)
        self.client.post(reverse('admin:knowledge_aiconfiguration_security'), {'action':'unlock','password':'SecretConfig12345!'})
        page = self.client.post(reverse('admin:knowledge_aiconfiguration_test'), {'llm': 'on'})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Porównanie ustawień')
        self.assertContains(page, 'repeat_penalty')
        self.assertContains(page, 'LATARNIA')

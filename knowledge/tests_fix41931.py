from unittest.mock import patch
from django.test import override_settings
from .tests_lab4191 import LabFixture
from .models import BenchmarkRun, AnswerCache, Document
from .benchmark import execute
from .rag import ask_with_diagnostics, citation_only
from .natural419 import natural


@override_settings(OLLAMA_EMBED_MODEL='lab-local', RAG_ADVANCED_ENABLED=True,
                   RAG_ADVANCED_RETRY=True, RAG_ADVANCED_VECTOR_VARIANTS=False)
class RepairTests(LabFixture):
    def test_only_refs(self):
        self.assertTrue(citation_only('[2]'))
        self.assertTrue(citation_only('[1], [3].'))
        self.assertFalse(citation_only('P1 [1]'))
        self.assertFalse(citation_only('30 [1]'))

    def test_repair(self):
        case = natural(Document.objects.all(), 1)[0]
        with patch('knowledge.rag.answer', side_effect=['[2]', 'P3 [1]']) as model:
            row = execute(self.user, case)
        self.assertTrue(row['ok'], row)
        self.assertEqual(row['first_citation'], '[2]')
        self.assertEqual(model.call_count, 2)
        self.assertNotIn('P3', model.call_args.args[0])
        self.api.assert_not_called()

    def test_failed(self):
        with patch('knowledge.rag.answer', return_value='[1]') as model:
            answer, _, diag = ask_with_diagnostics(self.user, 'Jaki priorytet ma utrata laptopa?')
        self.assertIn('sam przypis', answer)
        self.assertTrue(diag['citation_retry_failed'])
        self.assertEqual(model.call_count, 2)
        self.assertFalse(AnswerCache.objects.exists())
        self.api.assert_not_called()

    def test_stale(self):
        BenchmarkRun.objects.create(owner=self.user,label='Historia',state='done',cases=[],rows=[],
            config={'mode':'Ollama','version':'4.19.1'},corpus='old',suite='suite')
        response = self.client.get('/quality/')
        self.assertContains(response,'Raport historyczny')
        self.assertContains(response,'4.19.1')
        self.assertNotContains(response,'value="repeat"')

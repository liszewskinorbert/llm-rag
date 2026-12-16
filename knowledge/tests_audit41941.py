from django.test import override_settings, SimpleTestCase
from .audit41941 import metrics
from .benchmark import execute
from .tests_lab4191 import LabFixture
from .tests_grounded41932 import QUESTION, SLA
from .models import BenchmarkRun
from .labjobs import work


class Summary(SimpleTestCase):
    def test_history(self):
        m = metrics([dict(ok=True,grounding_mode='quote'), dict(ok=True,first_ok=False),dict(ok=False,first_ok=True)])
        self.assertEqual((m['n'],m['gained'],m['lost'],m['excluded']),(2,1,1,1))
        self.assertEqual(m['fallback'],'1/3 · 33.3%')
        self.assertEqual(metrics([])['first'],'brak danych')


@override_settings(OLLAMA_EMBED_MODEL='lab-local', RAG_ADVANCED_ENABLED=True, RAG_GROUNDED=True)
class Audit(LabFixture):
    def run_one(self, raw):
        self.chunk.text = SLA
        self.chunk.save()
        self.ollama.return_value={'message':{'content':raw,'thinking':'PRIVATE'}}
        return execute(self.user,dict(q=QUESTION,terms='23 minut',kind='manual',doc=self.doc.pk))

    def test_quote(self):
        r=self.run_one('{"answer":"9 godzin","source":1}')
        self.assertFalse(r['first_ok'])
        self.assertTrue(r['fallback'])
        self.assertTrue(r['ok'])
        self.assertNotIn('PRIVATE',str(r))
        self.assertNotIn('_first',r['calls'][0])
        self.assertEqual(self.ollama.call_count,1)

    def test_valid(self):
        r=self.run_one('{"answer":"23 minut","source":1}')
        self.assertTrue(r['first_ok'])
        self.assertFalse(r['fallback'])
        self.assertEqual(r['first_answer'],'23 minut [1]')

    def test_bad_json(self):
        r=self.run_one('[2]')
        self.assertFalse(r['first_ok'])
        self.assertEqual(r['raw_output'],'[2]')

    def test_exports(self):
        self.ollama.return_value={'message':{'content':'<script>test</script>'}}
        self.client.post('/quality/',{'action':'start','limit':'5'})
        run=BenchmarkRun.objects.latest('pk')
        work(run.pk)
        page=self.client.get('/quality/')
        self.assertContains(page,'Oryginalna odpowiedź LLM')
        self.assertContains(page,'&lt;script&gt;test')
        self.assertContains(self.client.get('/quality/?export=csv'),'raw_output')

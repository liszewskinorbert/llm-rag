from io import StringIO
from unittest.mock import patch
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings
from .tests_lab4191 import LabFixture
from .models import BenchmarkRun
from .retrieval_metrics import extra_fields, rankings, comparison, average
from .ranx_adapter import verify


class Measures(SimpleTestCase):
    def test_positions(self):
        row = dict(doc=2, doc_ids=[1,1,2], ref_chunk=9, chunk_ids=[1,2,3,4,5,9])
        v = extra_fields(row)
        self.assertAlmostEqual(v['doc_ndcg5'], .63092975)
        self.assertEqual(v['doc_ap5'], .5)
        self.assertEqual(v['chunk_ap5'], 0)
        self.assertAlmostEqual(v['chunk_ap10'], 1/6)

    def test_empty_and_errors(self):
        rows = [dict(doc=1, doc_ids=[]), dict(doc=1, doc_ids=[1]), dict(error='x',doc=1,doc_ids=[])]
        self.assertEqual(average(*rankings(rows, 'doc'))['map@10'], .5)
        self.assertEqual(rankings(rows,'chunk'), ({},{}))

    def test_pairs(self):
        ok = dict(doc=2,doc_ids=[2])
        bad = dict(doc=2,doc_ids=[1,2])
        delta = comparison([ok,ok],[bad,dict(bad,error='x')])[0]
        self.assertEqual(delta['n'], 1)
        self.assertEqual(delta['changes'][0][-1], .5)
        self.assertFalse(comparison([ok],[dict(ok,doc=1)]))

    def test_adapter(self):
        with patch.dict('sys.modules', ranx=__import__('types').SimpleNamespace(
                Run=dict,Qrels=dict,evaluate=lambda q,r,m: average(q,r))):
            result = verify([dict(doc=1,doc_ids=[]),dict(doc=2,doc_ids=[1,2])])
            self.assertEqual(result[0][3]['map@5'], .25)


@override_settings(OLLAMA_EMBED_MODEL='lab-local', RAG_ADVANCED_ENABLED=True,
                   RAG_ADVANCED_VECTOR_VARIANTS=False)
class History(LabFixture):
    def test_offline(self):
        out = StringIO()
        call_command('rag419','--user', self.user.username,'--retrieval-only',stdout=out)
        self.assertIn('MAP@5/10',out.getvalue())
        run = BenchmarkRun.objects.latest('pk')
        args = ['rag419','--user', self.user.username,'--score-run',str(run.pk)]
        with patch('knowledge.management.commands.rag419.snapshot',side_effect=AssertionError):
            out = StringIO()
            call_command(*args,stdout=out)
            self.assertIn('nDCG@5/10',out.getvalue())
            with patch.dict('sys.modules', ranx=None), self.assertRaises(CommandError):
                call_command(*args,'--ranx',stdout=out)
        self.assertEqual(BenchmarkRun.objects.count(),1)
        self.assertContains(self.client.get('/quality/'), 'MAP@5')
        self.assertContains(self.client.get('/quality/?export=csv'), 'chunk_ndcg10')
        call_command('rag419','--user',self.user.username,'--retrieval-only','--repeat',str(run.pk),stdout=out)
        self.assertContains(self.client.get('/quality/'), 'Zmiana rankingu')
        self.ollama.assert_not_called()

    def test_invalid_mode(self):
        with self.assertRaises(CommandError):
            call_command('rag419','--user',self.user.username,'--ranx')

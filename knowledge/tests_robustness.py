from collections import Counter
from io import StringIO
from importlib.util import find_spec
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings
from .natural419 import RULES
from .robustness import expand, report, LABELS
from .tests_lab4191 import LabFixture
from .models import BenchmarkRun
from .labjobs import work
from .ranking import identifiers


class Variants(SimpleTestCase):
    def test_helpdesk(self):
        cases=[dict(q=q,terms=f'ukryte{i}',doc=i,ref_chunk=i+50,evidence='cytat',ref_file='x')
               for i,(_,q) in enumerate(RULES,1)]
        rows=expand(cases)
        self.assertEqual(len(rows),153)
        self.assertEqual(len({r['q'].casefold() for r in rows}),len(rows))
        self.assertEqual(rows,expand(cases))
        self.assertEqual(set(r['variant'] for r in rows),set(LABELS))
        for row in rows:
            source=cases[row['family']-1]
            self.assertEqual(row['original_q'],source['q'])
            self.assertEqual(identifiers(row['q']),identifiers(source['q']))
            for key in ('doc','ref_chunk','evidence','terms','ref_file'):
                self.assertEqual(row[key],source[key])
            for term in ('VPN','MFA','P1','15','trzy','„Wyślij jako”'):
                if term in source['q']:
                    self.assertIn(term,row['q'])
            self.assertNotIn(row['terms'],row['q'])

    def test_protected(self):
        rows=expand([dict(q='Jakie zgłoszenie HD-07 P1 VPN 10.1.1.1 „Łączność” 15:30?')])
        self.assertEqual(len(rows),4)
        for r in rows:
            self.assertIn('HD-07 P1 VPN',r['q'])
            self.assertIn('10.1.1.1 „Łączność” 15:30',r['q'])
        with self.assertRaises(ValueError):
            expand(rows)

    def test_limit(self):
        with self.assertRaises(ValueError):
            expand([dict(q='x')]*21)

    def test_groups_and_errors(self):
        original=dict(family=1,q='abc',ok=True,error='',elapsed=3,variant='original',doc_r1=1)
        miss=dict(original,variant='typo',q='acb',ok=False,doc_r1=0)
        error=dict(miss,error='Timeout',family=2)
        stats=report([original,miss,error],[dict(miss,ok=True)])[1]
        self.assertEqual((stats['lost'],stats['pairs'],stats['errors'],stats['delta']),(1,1,1,-1))
        self.assertEqual(stats['top_n'],1)
        self.assertEqual(report([dict(original,ok=False),dict(miss,ok=True)])[1]['gained'],1)
        self.assertEqual(report([dict(ok=True)]),[])


@override_settings(OLLAMA_EMBED_MODEL='lab-local',RAG_ADVANCED_ENABLED=True,RAG_ADVANCED_VECTOR_VARIANTS=False)
class LanguageSuite(LabFixture):
    def test_repeat_and_preview(self):
        args=['rag419','--user',self.user.username,'--retrieval-only']
        call_command(*args,stdout=StringIO())
        base=BenchmarkRun.objects.latest('pk')
        params=args+['--repeat',str(base.pk),'--robustness']
        out=StringIO()
        call_command(*params,'--preview',stdout=out)
        self.assertIn('Fleksja',out.getvalue())
        self.assertEqual(BenchmarkRun.objects.count(),1)
        call_command(*params,stdout=StringIO())
        first=BenchmarkRun.objects.latest('pk')
        self.assertIsNone(first.baseline)
        self.assertGreater(len(first.cases),len(base.cases))
        with self.assertRaises(CommandError):
            call_command(*args,'--repeat',str(first.pk),'--robustness',stdout=StringIO())
        call_command(*args,'--repeat',str(first.pk),stdout=StringIO())
        second=BenchmarkRun.objects.latest('pk')
        self.assertEqual(second.baseline,first.pk)
        self.assertEqual(second.cases,first.cases)
        self.assertContains(self.client.get('/quality/'),'Zmiana zaliczeń względem')
        self.assertContains(self.client.get('/quality/?export=csv'),'original_q')
        if find_spec('reportlab'):
            self.assertTrue(self.client.get('/quality/?export=pdf').content.startswith(b'%PDF'))
        self.ollama.assert_not_called()
        self.api.assert_not_called()

    def test_panel(self):
        response=self.client.post('/quality/',dict(action='start',kind='robust',limit='20',retrieval='1'))
        self.assertEqual(response.status_code,302)
        run=BenchmarkRun.objects.latest('pk')
        work(run.pk)
        run.refresh_from_db()
        self.assertEqual(run.state,'done')
        self.assertContains(self.client.get('/quality/'),'Kategoria językowa')
        self.assertEqual(Counter(r['variant'] for r in run.rows)['original'],2)

    def test_generation(self):
        call_command('rag419','--user',self.user.username,'--robustness','--limit','1',stdout=StringIO())
        run=BenchmarkRun.objects.latest('pk')
        self.assertEqual(len(run.rows),8)
        self.assertEqual(len(report(run.rows)),8)
        self.assertContains(self.client.get('/quality/'),'pytanie bazowe 1')
        self.api.assert_not_called()

    def test_invalid_options(self):
        for opts in (['--limit','21'],['--gaps'],['--score-run','1'],['--demo']):
            with self.assertRaises(CommandError):
                call_command('rag419','--user',self.user.username,'--robustness',*opts,stdout=StringIO())
        self.assertFalse(BenchmarkRun.objects.exists())

from contextlib import contextmanager
from io import StringIO
from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from django.core.management import call_command, CommandError
from .tests_lab4191 import LabFixture
from .models import BenchmarkRun
from .benchmark import snapshot
from .deep4195 import request,display,groups,fields

ROW=dict(q='Priorytet?',answer='P1 [1]',context='[1] P1.\n\n[2] P2.',terms='P1',error='',ok=True,
         elapsed=20,provider='ollama',model='local',sources=[],reason='OK',coverage=100,doc=None)
RESULT=dict(model='test',threshold=70,profile='pełny',ms=30,scores=dict(
    relevance=dict(value=.7), hallucination=dict(value=.3)))

class Metrics(SimpleTestCase):
    def test_inverse(self):
        self.assertEqual(display(RESULT)['status'],'OK')
        self.assertEqual(fields(dict(deep4195=RESULT))['deep_hallucination'],30)
        self.assertEqual(display(dict(RESULT,scores={'hallucination':dict(value=.31)}))['status'],'Sprawdź')

    def test_missing(self):
        self.assertEqual(len(request(ROW,True)['chunks']),2)
        self.assertEqual(len(request(ROW,True)['keys']),6)
        self.assertEqual(len(request(dict(ROW,terms='@brak'),True)['keys']),3)
        self.assertIsNone(request(dict(ROW,context=''),True))
        self.assertIsNone(request(dict(ROW,error='timeout'),False))

    def test_errors(self):
        data=dict(RESULT,scores={'relevance':dict(error='Timeout')})
        g=groups([dict(deep4195=data),dict(deep4195=RESULT),{}])[0]
        self.assertEqual((g['n'],g['errors'],g['scores'][0][2]),(2,1,1))

@override_settings(OLLAMA_EMBED_MODEL='lab-local')
class JudgeCLI(LabFixture):
    def setUp(self):
        super().setUp()
        self.run1=BenchmarkRun.objects.create(owner=self.user,label='Qwen',config=dict(mode='Ollama'),
            corpus=snapshot(self.user)[1],state='done',cases=[ROW,ROW],rows=[ROW,ROW])
        self.args=['rag419','--user',self.user.username,'--deepeval',str(self.run1.pk),'--judge','test']
        self.seen=[]
        @contextmanager
        def fake(model):
            def ask(data):
                self.seen.append(data)
                return {k:dict(value=.9,reason='<test>') for k in data['keys']}
            yield ask
        self.enterContext(patch('knowledge.deep4195.worker',fake))

    def test_resume(self):
        for count in (1,2,2):
            call_command(*self.args,'--limit','1',stdout=StringIO())
            self.assertEqual(len(self.seen),count)
        self.run1.refresh_from_db()
        self.assertTrue(self.run1.rows[0]['ok'])
        self.assertEqual(self.run1.rows[0]['answer'],ROW['answer'])
        self.ollama.assert_not_called()
        self.api.assert_not_called()
        self.assertContains(self.client.get('/quality/'),'&lt;test&gt;')
        self.assertContains(self.client.get('/quality/?export=csv'),'deep_faith')
        from importlib.util import find_spec
        if find_spec('reportlab'):
            self.assertTrue(self.client.get('/quality/?export=pdf').content.startswith(b'%PDF'))

    def test_preview(self):
        call_command(*self.args,'--preview',stdout=StringIO())
        self.assertFalse(self.seen)

    def test_invalid(self):
        for extra in (['--threshold','49'],['--openai'],['--retrieval-only'],['--judge','test-cloud']):
            with self.assertRaises(CommandError):
                call_command(*self.args,*extra,stdout=StringIO())
        self.run1.config={'mode':'Retrieval'}
        self.run1.save()
        with self.assertRaises(CommandError):
            call_command(*self.args,stdout=StringIO())
        self.assertFalse(self.seen)

    def test_changed_index(self):
        self.run1.corpus='old'
        self.run1.save()
        with self.assertRaises(CommandError):
            call_command(*self.args,stdout=StringIO())
        self.assertFalse(self.seen)

    def test_partial_resume_and_history(self):
        call_command(*self.args,stdout=StringIO())
        self.run1.refresh_from_db()
        scores=self.run1.rows[0]['deep4195']['scores']
        scores['relevance']={'value':0.0}
        scores['faith']={'error':'OverflowError'}
        self.run1.save()
        self.seen.clear()
        out=StringIO()
        call_command(*self.args,'--retry-errors','--preview',stdout=out)
        self.assertIn('Próba 1 · Faithfulness',out.getvalue())
        self.assertNotIn('Answer Relevancy',out.getvalue())
        call_command(*self.args,'--retry-errors',stdout=out)
        self.assertEqual([x['keys'] for x in self.seen],[['faith']])
        self.run1.refresh_from_db()
        row=self.run1.rows[0]
        self.assertEqual(row['deep4195']['scores']['relevance']['value'],0)
        self.assertEqual(row['deep_history'][0]['scores']['faith']['error'],'OverflowError')
        self.assertContains(self.client.get('/quality/'),'Historia ocen DeepEval')
        self.assertContains(self.client.get('/quality/'),'data-deep="1"')

    def test_case_only(self):
        call_command(*self.args,'--case-no','2','--rescore',stdout=StringIO())
        self.run1.refresh_from_db()
        self.assertNotIn('deep4195',self.run1.rows[0])
        self.assertIn('deep4195',self.run1.rows[1])
        with self.assertRaises(CommandError):
            call_command(*self.args,'--rescore','--retry-errors',stdout=StringIO())


class WorkerDetails(SimpleTestCase):
    def test_parts(self):
        from types import SimpleNamespace as Obj
        from .deep_worker4195 import decisions, JudgeFailure
        m=Obj(statements=['a','b'],claims=['a','b'],verdicts=[Obj(verdict='yes',reason=None),Obj(verdict='borderline',reason='x')])
        self.assertTrue(decisions(m,'relevance')[1]['passed'])
        self.assertFalse(decisions(m,'faith')[1]['passed'])
        m.verdicts.pop()
        with self.assertRaises(JudgeFailure):
            decisions(m,'faith')

    def test_length(self):
        from .deep_worker4195 import checked_reply, JudgeFailure
        from unittest.mock import Mock
        send=Mock(side_effect=[dict(done_reason='length'),dict(done_reason='stop')])
        payload={'options':{'num_predict':1024}}
        self.assertEqual(checked_reply(payload,send)['done_reason'],'stop')
        self.assertEqual(payload['options']['num_predict'],2048)
        with self.assertRaisesRegex(JudgeFailure,'8192'):
            checked_reply(payload,Mock(return_value={'prompt_eval_count':8192}))

    @patch('knowledge.deep_worker4195.time.sleep')
    def test_http(self,sleep):
        from .deep_worker4195 import checked_reply, JudgeFailure
        from unittest.mock import Mock
        send=Mock(side_effect=[JudgeFailure('Ollama HTTP 503'),dict(done_reason='stop')])
        self.assertEqual(checked_reply({},send)['done_reason'],'stop')
        with self.assertRaisesRegex(JudgeFailure,'404'):
            checked_reply({},Mock(side_effect=JudgeFailure('Ollama HTTP 404')))

from unittest.mock import patch
from io import StringIO
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from .models import BenchmarkRun, Document, Chunk, AnswerCache, QueryLog
from .natural419 import natural
from .compact419 import compact,intent
from .benchmark import execute
from .labjobs import work
from site_controls.models import SiteDisplay


class LabFixture(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_superuser(username='tester-local')
        SiteDisplay.objects.update(quality_lab=True)
        self.client.force_login(self.user)
        self.doc=Document.objects.create(owner=self.user,filename='wiedza.txt',status='ready',embedding_model='lab-local')
        self.text='Utrata urządzenia służbowego jest incydentem P3.\nZa dokumentację odpowiada redakcja.'
        self.chunk=Chunk.objects.create(document=self.doc,position=0,text=self.text,vector=[1,0])
        self.spawn=self.enterContext(patch('knowledge.labjobs.subprocess.Popen'))
        self.enterContext(patch('knowledge.rag.embeddings',return_value=[[1,0]]))
        self.ollama=self.enterContext(patch('knowledge.ai_providers._ollama',return_value={
            'message':{'content':'P3 [1]'},'eval_duration':500000000,'eval_count':5,
            'prompt_eval_count':110,'prompt_eval_duration':120000000,'done_reason':'stop'}))
        self.api=self.enterContext(patch('knowledge.rag.routing.openai_answer'))



@override_settings(OLLAMA_EMBED_MODEL="lab-local", RAG_ADVANCED_ENABLED=True,
                   RAG_ADVANCED_RETRY=False, RAG_ADVANCED_VECTOR_VARIANTS=False)
class Test4191(LabFixture):
    def start(self):
        response=self.client.post('/quality/',{'action':'start','limit':'5','openai':'1'})
        self.assertEqual(response.status_code,302)
        return BenchmarkRun.objects.latest('pk')

    def test_grounded(self):
        cases=natural(Document.objects.all(),5)
        self.assertEqual(len(cases),2)
        self.assertEqual(cases[0]['terms'],'P3')
        self.assertIn(cases[0]['evidence'],self.text)
        self.assertNotIn('P3',cases[0]['q'])
        self.assertEqual(cases[1]['terms'],'redakcja')
        out=StringIO()
        call_command('rag419',user=self.user.username,preview=True,stdout=out)
        self.assertIn('P3',out.getvalue())
        self.ollama.assert_not_called()

    def test_cycle(self):
        a=self.start()
        self.assertContains(self.client.get('/quality/'),'labprogress')
        self.start()
        self.spawn.assert_called_once()
        work(a.pk)
        work(a.pk)
        a.refresh_from_db()
        self.assertEqual(a.state,'done')
        self.assertEqual(len(a.rows),2)
        r=a.rows[0]
        self.assertTrue(r['ok'],r)
        self.assertEqual((r['prompt_tokens'],r['output_tokens'],r['tps'],r['prompt_ms']),(110,5,10,120))
        self.assertIn(self.text,r['context'])
        self.assertTrue(r['present'])
        self.assertEqual(self.ollama.call_count,2)
        self.assertEqual(self.client.get('/quality/?progress=1').json()['n'],2)
        self.assertContains(self.client.get('/quality/'),'Cytat wzorcowy')
        self.client.post('/quality/',{'action':'repeat'})
        b=BenchmarkRun.objects.latest('pk')
        self.assertEqual(b.baseline,a.pk)
        self.assertEqual(b.cases,a.cases)
        self.api.assert_not_called()
        self.assertFalse(AnswerCache.objects.exists() or QueryLog.objects.exists())

    def test_stop(self):
        a=self.start()
        self.client.post('/quality/',{'action':'stop'})
        work(a.pk)
        self.ollama.assert_not_called()
        a=self.start()
        def stop(*args,**kwargs):
            self.client.post('/quality/',{'action':'stop'})
            return {'message':{'content':'P3 [1]'}}
        self.ollama.side_effect=stop
        work(a.pk)
        a.refresh_from_db()
        self.assertEqual((a.state,len(a.rows)),('stopped',1))

    def test_start_failure(self):
        self.spawn.side_effect=OSError()
        self.assertEqual(self.start().state,'stopped')

    def test_denial(self):
        a=self.start()
        other=get_user_model().objects.create_superuser(username='tester2')
        self.client.force_login(other)
        self.assertEqual(self.client.post(f'/quality/?run={a.pk}',{'action':'stop'}).status_code,404)
        self.assertEqual(self.client.get(f'/quality/?run={a.pk}&progress=1').status_code,404)
        self.user.is_superuser=False
        self.user.save()
        work(a.pk)
        self.ollama.assert_not_called()

    def test_context_is_not_document(self):
        case=natural(Document.objects.all(),1)[0]
        case['evidence']='Inny fragment z P3.'
        r=execute(self.user,case)
        self.assertTrue(r['top'])
        self.assertFalse(r['present'])
        self.assertFalse(r['ok'])
        self.assertEqual(r['reason'],'Brak wzorca w kontekście')

    def test_caps(self):
        self.assertEqual(intent('Jakiego wyrazu brakuje w „[…] ABC”?'),'EXTRACTION')
        items=[object()]*10
        for q,n in [('Jaki kod zgłoszenia?',1),('Kto decyduje?',2),('Co zrobić po utracie laptopa?',3),('Porównaj dwie procedury',8)]:
            self.assertEqual(len(compact(q,items)),n)

    def test_disabled_gate(self):
        SiteDisplay.objects.update(quality_lab=False)
        self.assertEqual(self.client.post('/quality/',{'action':'start'}).status_code,404)
        self.spawn.assert_not_called()


@override_settings(OLLAMA_EMBED_MODEL='lab-local', RAG_ADVANCED_ENABLED=True,
                   RAG_ADVANCED_VECTOR_VARIANTS=False)
class RetrievalTests(LabFixture):

    def test_cli(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('rag419', '--user', self.user.username, '--retrieval-only', '--openai')
        out = StringIO()
        call_command('rag419', '--user', self.user.username, '--retrieval-only', stdout=out)
        run = BenchmarkRun.objects.latest('pk')
        self.assertIn('Recall@1/5/10', out.getvalue())
        self.assertEqual(run.rows[0]['chunk_rank'], 1)
        self.assertEqual(run.rows[0]['doc_context'], 1)
        self.assertEqual(run.state, 'done')
        self.assertFalse(QueryLog.objects.exists())
        self.assertFalse(AnswerCache.objects.exists())
        with self.assertRaises(CommandError):
            call_command('rag419', '--user', self.user.username, '--repeat', str(run.pk))
        self.ollama.assert_not_called()
        self.api.assert_not_called()

    def test_panel_worker_exports(self):
        self.client.post('/quality/', {'action':'start', 'limit':'5', 'retrieval':'1'})
        run = BenchmarkRun.objects.latest('pk')
        work(run.pk)
        run.refresh_from_db()
        self.assertEqual(run.state, 'done')
        self.assertEqual(run.rows[0]['chunk_ids'], [self.chunk.pk])
        url = f'/quality/?run={run.pk}'
        self.assertContains(self.client.get(url), 'Context Recall')
        self.assertContains(self.client.get(url + '&export=csv'), 'chunk_r10')
        self.client.post(url, {'action':'repeat'})
        rerun = BenchmarkRun.objects.latest('pk')
        self.assertEqual(rerun.baseline, run.pk)
        self.assertEqual(rerun.config['mode'], 'Retrieval')
        self.ollama.assert_not_called()
        self.api.assert_not_called()

    def test_pdf(self):
        from importlib.util import find_spec
        if not find_spec('reportlab'):
            self.skipTest('Brak opcjonalnego ReportLab')
        call_command('rag419', '--user', self.user.username, '--retrieval-only', stdout=StringIO())
        response = self.client.get('/quality/?export=pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_revoked_scope(self):
        from django.core.exceptions import PermissionDenied
        from .rag import retrieve_only
        with patch('knowledge.rag.sources_allowed', return_value=False):
            with self.assertRaises(PermissionDenied):
                retrieve_only(self.user, 'Kto odpowiada za dokumentację?')
        self.ollama.assert_not_called()
        self.api.assert_not_called()

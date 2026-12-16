from io import StringIO, BytesIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.management import call_command,CommandError
from django.test import TestCase,override_settings
from site_controls.models import SiteDisplay
from .models import BenchmarkRun,Document,Chunk,EvaluationCase,QueryLog,AnswerCache
from .benchmark import score,generate
from .demo419 import dataset,NAME


@override_settings(OLLAMA_EMBED_MODEL='lab-test',RAG_ADVANCED_RETRY=False,
                   RAG_ADVANCED_VECTOR_VARIANTS=False)
class LabTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_superuser(username='lab419')
        self.client.force_login(self.user)
        SiteDisplay.objects.filter(pk=1).update(quality_lab=True)
        self.doc=Document.objects.create(owner=self.user,filename=NAME,embedding_model='lab-test',status='ready')
        self.chunk=Chunk.objects.create(document=self.doc,position=0,vector=[1,0],
            text='Numer urządzenia XR-120 oznacza monitor w administracji.')
        self.case=EvaluationCase.objects.create(owner=self.user,question='Podaj numer monitora w administracji',
            expected_terms='XR-120',expected_document=self.doc)
        self.enterContext(patch('knowledge.rag.embeddings',return_value=[[1,0]]))
        self.model=self.enterContext(patch('knowledge.rag.answer',return_value='Numer XR-120 [1].'))
        self.api=self.enterContext(patch('knowledge.rag.routing.openai_answer'))

    def cmd(self,*args):
        call_command('rag419','--user','lab419',*args,stdout=StringIO())
        return BenchmarkRun.objects.order_by('-pk').first()

    def test_isolation(self):
        a=self.cmd('--manual')
        b=self.cmd('--repeat',str(a.pk))
        self.assertTrue(a.rows[0]['ok'],a.rows[0])
        self.assertEqual(b.baseline,a.pk)
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(QueryLog.objects.exists())
        self.assertFalse(AnswerCache.objects.exists())
        self.api.assert_not_called()

    def test_regression(self):
        a=self.cmd('--manual')
        self.model.return_value='Numer XR-999 [1]'
        with self.assertRaises(CommandError):
            self.cmd('--repeat',str(a.pk),'--fail-on-regression')
        self.assertContains(self.client.get('/quality/'),'REGRESJA')

    def test_changed_index(self):
        a=self.cmd('--manual')
        Document.objects.filter(pk=self.doc.pk).update(index_revision=4)
        with self.assertRaises(CommandError):
            self.cmd('--repeat',str(a.pk))

    def test_demo_and_preview(self):
        self.cmd('--demo','--preview')
        self.model.assert_not_called()
        self.assertFalse(BenchmarkRun.objects.exists())
        self.assertEqual(len({q for _,qs in dataset() for q,t in qs}),200)
        cases=generate(Document.objects.all(),10)
        self.assertTrue(cases)
        self.assertNotIn(cases[0]['terms'],cases[0]['q'].split('„')[1])

    def test_signals(self):
        for ans in ('Numer XR-120 [0]','Numer XR-120 [5]','To nie XR-120 [1]','XR-120 77 [1]','XR-120'):
            self.assertFalse(score(dict(doc=1,terms='XR-120'),ans,[dict(number=1,document_id=1,excerpt='XR-120')],'XR-120')['ok'])

    def test_report_and_review(self):
        a=self.cmd('--manual')
        url='/quality/?run='+str(a.pk)
        self.assertContains(self.client.get(url),'XR-120')
        self.assertEqual(self.client.post(url,{'row':0,'verdict':'tak'}).status_code,302)
        a.refresh_from_db()
        self.assertEqual(a.rows[0]['human'],'tak')
        self.assertIn(b'XR-120',self.client.get(url+'&export=csv').content)
        pdf=self.client.get(url+'&export=pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        from pypdf import PdfReader
        self.assertIn('XR-120',PdfReader(BytesIO(pdf.content)).pages[0].extract_text())

    def test_denied(self):
        a=self.cmd('--manual')
        other=get_user_model().objects.create_superuser(username='admin2')
        self.client.force_login(other)
        url='/quality/?run='+str(a.pk)
        self.assertEqual(self.client.get(url+'&export=csv').status_code,404)
        self.assertEqual(self.client.post(url,{'row':0,'verdict':'tak'}).status_code,404)
        self.client.force_login(self.user)
        SiteDisplay.objects.update(quality_lab=False)
        self.assertEqual(self.client.get(url+'&export=pdf').status_code,404)

    def test_failed_answer(self):
        self.model.side_effect=RuntimeError('sensitive')
        a=self.cmd('--manual')
        self.assertEqual(a.rows[0]['error'],'RuntimeError')
        self.assertNotContains(self.client.get('/quality/'),'sensitive')

    def test_cloud_requires_individual_confirmation(self):
        with patch('builtins.input',return_value='NIE'),self.assertRaises(CommandError):
            self.cmd('--manual','--openai')
        self.model.assert_not_called()
        self.api.assert_not_called()

    def test_refusal_and_evidence(self):
        self.assertTrue(score(dict(doc=None,terms='@brak'),'Nie znalazłem odpowiedzi w dokumentach.',[], '')['ok'])
        self.assertFalse(score(dict(doc=None,terms='@brak'),'Na pewno tak.',[], '')['ok'])
        self.assertFalse(score(dict(doc=1,terms='monitor'),'monitor [1]',[dict(number=1,document_id=1,excerpt='drukarka')],'drukarka')['ok'])

    def test_all_200_demo_questions(self):
        a=self.cmd('--demo')
        self.assertEqual(len(a.rows),200)
        self.assertEqual(self.model.call_count,200)
        self.assertFalse(QueryLog.objects.exists())
        self.api.assert_not_called()
        self.assertContains(self.client.get('/quality/'),'200/200')

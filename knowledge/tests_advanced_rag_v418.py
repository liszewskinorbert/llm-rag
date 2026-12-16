from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from .models import Document, Chunk, AnswerCache
from .rag import ask_with_diagnostics

QUESTION = 'Co należy zrobić, jeżeli tylko jeden pracownik zgłasza problem z połączeniem VPN?'
GOOD = 'HelpDesk ustala priorytet, wykonuje diagnostykę i przekazuje zgłoszenie [1].'

@override_settings(OLLAMA_EMBED_MODEL='test-v418', RAG_ACL_ALLOW_REMOTE_MODELS=False,
                   RAG_ADVANCED_ENABLED=True, RAG_ADVANCED_RETRY=False,
                   RAG_ADVANCED_VECTOR_VARIANTS=False, RAG_MIN_SIMILARITY=.35)
class AdvancedPipelineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U=get_user_model()
        it,_=Group.objects.get_or_create(name='IT')
        hr,_=Group.objects.get_or_create(name='Kadry')
        cls.user=U.objects.create_user(username='rag418_it'); cls.user.groups.add(it)
        cls.admin=U.objects.create_superuser(username='rag418_admin')
        cls.doc=Document.objects.create(owner=cls.user,department=it,filename='vpn.txt',file='documents/vpn.txt',status='ready',embedding_model='test-v418')
        cls.wrong=Chunk.objects.create(document=cls.doc,position=0,section_title='Objawy',text='Jeżeli VPN działa, ale jeden folder nie działa, sprawdź dostęp. Trzy osoby zgłaszają VPN: P2.',vector=[.724,.69])
        cls.right=Chunk.objects.create(document=cls.doc,position=1,section_title='Priorytet',text='Pojedyncze zgłoszenie VPN obsługuje HelpDesk. Ustala priorytet, przeprowadza diagnostykę i przekazuje nierozwiązane zgłoszenie.',vector=[.665,.747])
        secret=Document.objects.create(owner=cls.user,department=hr,filename='secret.txt',file='documents/secret.txt',status='ready',embedding_model='test-v418')
        cls.hidden=Chunk.objects.create(document=secret,position=0,text='NIEDOSTEPNY_ZNACZNIK',vector=[1,0])

    def test_ranking_and_acl(self):
        with patch('knowledge.rag.embeddings',return_value=[[1,0]]), patch('knowledge.rag.answer',return_value=GOOD) as llm:
            _,sources,d=ask_with_diagnostics(self.user,QUESTION,bypass_cache=True,detailed=True)
        self.assertEqual(sources[0]['chunk_id'],self.right.pk)
        self.assertNotIn('NIEDOSTEPNY_ZNACZNIK',llm.call_args.args[1])
        self.assertNotIn(self.hidden.pk,[x['chunk_id'] for x in d['advanced_trace']['candidates']])
        self.assertEqual(d['llm_context'],llm.call_args.args[1])

    def test_fresh_not_cached(self):
        with patch('knowledge.rag.embeddings',return_value=[[1,0]]), patch('knowledge.rag.answer',side_effect=[GOOD,'Nowa odpowiedź [1]']) as llm:
            ask_with_diagnostics(self.user,QUESTION)
            result,_,d=ask_with_diagnostics(self.user,QUESTION,bypass_cache=True,detailed=True)
            self.assertEqual(result,'Nowa odpowiedź [1]')
            self.assertFalse(d['cache_hit'])
            self.assertTrue(d['cache_bypassed'])
            self.assertEqual(llm.call_count,2)
        self.assertEqual(AnswerCache.objects.get(owner=self.user).answer,GOOD)

    def test_admin_only_checkbox_backend(self):
        self.client.force_login(self.user)
        with patch('knowledge.views.ask_with_diagnostics',return_value=('OK',[],{})) as fn:
            self.client.post(reverse('home'),{'action':'ask','question':QUESTION,'rag_fresh':'1'})
            self.assertEqual(fn.call_args.kwargs,{})
        self.client.force_login(self.admin)
        with patch('knowledge.views.ask_with_diagnostics',return_value=('OK',[],{})) as fn:
            self.client.post(reverse('home'),{'action':'ask','question':QUESTION,'rag_fresh':'1'})
            self.assertEqual(fn.call_args.kwargs,{'bypass_cache':True,'detailed':True})

    @override_settings(RAG_ADVANCED_RETRY=True)
    def test_bounded_retry(self):
        with patch('knowledge.rag.embeddings',return_value=[[1,0]]), patch('knowledge.rag.answer',side_effect=['Sprawdź folder [1].',GOOD]) as llm:
            answer,_,d=ask_with_diagnostics(self.user,QUESTION,bypass_cache=True)
        self.assertEqual(answer,GOOD)
        self.assertEqual(llm.call_count,2)
        self.assertTrue(d['advanced_retry_used'])

    @override_settings(RAG_ADVANCED_VECTOR_VARIANTS=True)
    def test_local_query_expansion_batched(self):
        with patch('knowledge.rag.embeddings',return_value=[[1,0],[1,0]]) as embed, patch('knowledge.rag.answer',return_value=GOOD):
            _,_,d=ask_with_diagnostics(self.user,QUESTION,bypass_cache=True)
        self.assertEqual(embed.call_count,1)
        self.assertEqual(len(embed.call_args.args[0]),2)
        self.assertEqual(d['embedded_query_count'],2)

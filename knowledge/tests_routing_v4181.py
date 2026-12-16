"""Django integration tests. No real API/Ollama calls; isolated test database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from . import rag, ai_routing, ai_providers
from .department_acl import scope_token
from .knowledge_review import policy as kqg_policy
from .models import (AIConfiguration, SharedCloudAIConfiguration, DepartmentCloudPolicy,
                     Document, Chunk, AnswerCache, QueryLog)

Q = 'Jak działa VPN?'
LOCAL = 'Odpowiedź lokalna [1].'
CLOUD = 'Odpowiedź OpenAI na podstawie instrukcji [1].'

class FakeResponse:
    def __init__(self, answer=CLOUD, status_code=200, status='completed'):
        self.status_code=status_code
        self.ok=200 <= status_code < 400
        self.headers={'x-request-id':'req_fixture'}
        self.body={'id':'resp_fixture','model':'gpt-5.4-mini-test','status':status,
                   'output':[{'type':'message','content':[{'type':'output_text','text':answer}]}],
                   'usage':{'input_tokens':100,'output_tokens':20,'total_tokens':120}}
    def json(self): return self.body

@override_settings(RAG_ACL_ALLOW_REMOTE_MODELS=False, RAG_ADVANCED_ENABLED=True,
                   RAG_ADVANCED_VECTOR_VARIANTS=False, RAG_ADVANCED_RETRY=False,
                   RAG_MIN_SIMILARITY=.35, KQG_CLOUD_DEPARTMENTS=('IT','Kadry'))
class RoutingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U=get_user_model()
        cls.admin=U.objects.create_superuser(username='routing_admin')
        cls.user=U.objects.create_user(username='routing_it')
        cls.staff=U.objects.create_user(username='routing_staff',is_staff=True)
        cls.it,_=Group.objects.get_or_create(name='IT')
        cls.hr,_=Group.objects.get_or_create(name='Kadry')
        cls.user.groups.add(cls.it); cls.staff.groups.add(cls.it)
        AIConfiguration.objects.update_or_create(pk=1, defaults={'owner':cls.admin,
            'owner_uses_local':False,'is_active':True,'llm_provider':'ollama',
            'embedding_provider':'ollama','ollama_embed_model':'test-v4181','ollama_url':'http://127.0.0.1:11434'})
        SharedCloudAIConfiguration.objects.update_or_create(pk=1, defaults={'is_active':True,
            'llm_provider':'openai','embedding_provider':'ollama','openai_chat_model':'gpt-5.4-mini',
            'openai_key_ciphertext':'fixture-encrypted','cloud_max_output_tokens':1000,'openai_extra':{}})
        DepartmentCloudPolicy.objects.update_or_create(department=cls.it, defaults={'allow_rag':True,'allow_retry':False,'block_kqg':False})
        DepartmentCloudPolicy.objects.update_or_create(department=cls.hr, defaults={'allow_rag':False,'allow_retry':False,'block_kqg':False})
        cls.doc=Document.objects.create(owner=cls.user,department=cls.it,filename='vpn.txt',file='documents/vpn.txt',status='ready',embedding_model='test-v4181')
        cls.chunk=Chunk.objects.create(document=cls.doc,position=0,text='VPN: instrukcja testowa dostępna dla IT.',vector=[1,0])
        cls.hr_doc=Document.objects.create(owner=cls.admin,department=cls.hr,filename='hr.txt',file='documents/hr.txt',status='ready',embedding_model='test-v4181')
        cls.hr_chunk=Chunk.objects.create(document=cls.hr_doc,position=0,text='NIEDOZWOLONE_KADRY',vector=[1,0])

    def setUp(self):
        temp=self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(RAG_USAGE_DB_PATH=Path(temp)/'usage.sqlite3'))
        self.embed=self.enterContext(patch('knowledge.rag.embeddings',side_effect=self.local_embed))
        self.local=self.enterContext(patch('knowledge.rag.answer',side_effect=self.local_answer))
        self.rank=self.enterContext(patch('knowledge.rag.rank_chunks',side_effect=self.rank_it))
        self.http=self.enterContext(patch('requests.post',return_value=FakeResponse()))
        self.decrypt=self.enterContext(patch('knowledge.ai_routing.decrypt_secret',return_value='sk-fixture-not-a-real-key'))

    def local_embed(self, texts):
        self.assertEqual(ai_providers.embedding_provider(),'ollama')
        self.assertEqual(ai_providers.llm_provider(),'ollama')
        return [[1,0] for _ in texts]

    def local_answer(self, question, context):
        self.assertEqual(ai_providers.llm_provider(),'ollama')
        return LOCAL

    @staticmethod
    def ranked(chunks):
        return [(1.,1.,c,{'bm25':1.,'ranking_score':1.,'exact_identifier':False}) for c in chunks]

    def rank_it(self, question, vector, chunks, **kwargs):
        return self.ranked([c for c in chunks if c.pk==self.chunk.pk])

    def run_query(self, user=None, consent=True, fresh=True, question=Q):
        return rag.ask_with_diagnostics(user or self.admin, question, bypass_cache=fresh,
                                         detailed=True, cloud_consent=consent)

    def test_allowed_openai_and_usage(self):
        result,sources,d=self.run_query()
        self.assertEqual(result,CLOUD)
        self.assertEqual(d['routing']['configured_provider'],'openai')
        self.assertEqual(d['routing']['actual_provider'],'openai')
        self.assertEqual(d['routing']['actual_model'],'gpt-5.4-mini-test')
        self.assertEqual(d['routing']['api_calls'][0]['http_status'],200)
        self.assertEqual(d['routing']['api_calls'][0]['request_id'],'req_fixture')
        self.assertEqual(d['usage']['total_tokens'],120)
        self.assertEqual(d['usage']['calls'],1)
        self.assertEqual(QueryLog.objects.get(pk=d['query_id']).model_name,'openai:gpt-5.4-mini-test')
        self.http.assert_called_once(); self.local.assert_not_called()
        args,kw=self.http.call_args
        self.assertEqual(args[0],'https://api.openai.com/v1/responses')
        self.assertFalse(kw['allow_redirects']); self.assertFalse(kw['json']['store'])
        self.assertEqual(kw['json']['model'],'gpt-5.4-mini')
        self.assertEqual(kw['json']['input'],d['logical_prompt'])
        self.assertEqual(kw['json']['instructions'],d['logical_system'])
        self.assertIn('VPN: instrukcja',kw['json']['input'])
        self.assertNotIn('NIEDOZWOLONE_KADRY',kw['json']['input'])
        self.assertNotIn('sk-fixture-not-a-real-key',str(d))

    def test_no_consent(self):
        result,_,d=self.run_query(consent=False)
        self.assertEqual(result,LOCAL);self.assertEqual(d['routing']['actual_provider'],'ollama')
        self.http.assert_not_called();self.decrypt.assert_not_called()

    def test_mixed_context_local(self):
        self.rank.side_effect=lambda q,v,chunks,**kw:self.ranked(chunks)
        result,sources,d=self.run_query()
        self.assertEqual(result,LOCAL);self.assertEqual(len(sources),2)
        self.assertFalse(d['routing']['cloud_allowed']);self.http.assert_not_called()

    def test_unassigned_context_local(self):
        Document.objects.filter(pk=self.doc.pk).update(department=None)
        _,_,d=self.run_query()
        self.assertFalse(d['routing']['cloud_allowed']);self.http.assert_not_called()

    def test_nonstaff_cannot_force_cloud(self):
        _,_,d=self.run_query(user=self.user)
        self.assertEqual(d['routing']['actual_provider'],'ollama');self.http.assert_not_called()

    def test_staff_acl_limits_context(self):
        self.rank.side_effect=lambda q,v,chunks,**kw:self.ranked(chunks)
        result,sources,d=self.run_query(user=self.staff)
        self.assertEqual(result,CLOUD);self.assertEqual(len(sources),1)
        self.assertNotIn('NIEDOZWOLONE_KADRY',self.http.call_args.kwargs['json']['input'])

    def test_secret_question_blocks_api(self):
        _,_,d=self.run_query(question='VPN, hasło: test-secret-123')
        self.assertFalse(d['routing']['cloud_allowed']);self.http.assert_not_called()

    def test_secret_in_selected_context_blocks_api(self):
        Chunk.objects.filter(pk=self.chunk.pk).update(text='VPN, api_key: fixture-secret')
        _,_,d=self.run_query()
        self.assertFalse(d['routing']['cloud_allowed']);self.http.assert_not_called()

    def test_context_mutation_detected(self):
        def mutate(q,v,chunks,**kw):
            selected=self.rank_it(q,v,chunks,**kw)
            Chunk.objects.filter(pk=self.chunk.pk).update(text='Nowa wersja')
            return selected
        self.rank.side_effect=mutate
        with self.assertRaises(PermissionDenied): self.run_query()
        self.http.assert_not_called()

    def test_revoke_before_api(self):
        real=ai_routing.authorize_cloud
        count=0
        def revoke(*args,**kwargs):
            nonlocal count
            route=real(*args,**kwargs);count+=1
            if count==1:
                self.assertTrue(route.allowed)
                DepartmentCloudPolicy.objects.filter(department=self.it).update(allow_rag=False)
            return route
        with patch('knowledge.ai_routing.authorize_cloud',side_effect=revoke):
            with self.assertRaises(PermissionDenied): self.run_query()
        self.http.assert_not_called()

    def test_separate_cache_recheck_and_revocation(self):
        result,_,_=self.run_query(consent=False,fresh=False);self.assertEqual(result,LOCAL)
        result,_,d=self.run_query(fresh=False);self.assertEqual(result,CLOUD);self.assertFalse(d['cache_hit'])
        result,_,d=self.run_query(fresh=False);self.assertEqual(result,CLOUD);self.assertTrue(d['cache_hit'])
        self.http.assert_called_once();self.assertEqual(AnswerCache.objects.filter(owner=self.admin).count(),2)
        DepartmentCloudPolicy.objects.filter(department=self.it).update(allow_rag=False)
        result,_,d=self.run_query(fresh=False);self.assertEqual(result,LOCAL);self.assertFalse(d['cache_hit'])
        self.http.assert_called_once()

    def test_cloud_retry_bounded_and_reported(self):
        DepartmentCloudPolicy.objects.filter(department=self.it).update(allow_retry=True)
        self.http.side_effect=[FakeResponse('Brak odsyłaczy.'),FakeResponse(CLOUD)]
        result,_,d=self.run_query()
        self.assertEqual(result,CLOUD);self.assertEqual(self.http.call_count,2)
        self.assertTrue(d['routing']['retry_used']);self.assertEqual(d['usage']['calls'],2)
        self.assertEqual(d['routing']['answer_call'],2)

    def test_default_no_retry_no_cache_for_bad_citations(self):
        self.http.return_value=FakeResponse('Odpowiedź [9].')
        _,_,d=self.run_query(fresh=False)
        self.http.assert_called_once();self.assertIn('odsyłacze poza przekazanymi źródłami',d['routing']['quality_issues'])
        self.assertFalse(AnswerCache.objects.filter(owner=self.admin).exists())

    def test_no_hidden_fallback_after_http_error(self):
        self.http.return_value=FakeResponse(status_code=401)
        with self.assertRaisesRegex(ai_providers.AIProviderError,'HTTP 401'):
            self.run_query()
        self.local.assert_not_called()

    def test_kqg_independent_and_restrictable(self):
        kqg_policy(self.doc,self.admin)
        DepartmentCloudPolicy.objects.filter(department=self.it).update(block_kqg=True)
        with self.assertRaises(PermissionDenied): kqg_policy(self.doc,self.admin)
        result,_,d=self.run_query();self.assertEqual(result,CLOUD);self.assertTrue(d['routing']['cloud_allowed'])
        with self.settings(KQG_CLOUD_DEPARTMENTS=()):
            DepartmentCloudPolicy.objects.filter(department=self.it).update(block_kqg=False)
            with self.assertRaises(PermissionDenied): kqg_policy(self.doc,self.admin)

    def test_admin_policy_permissions(self):
        url=reverse('admin:knowledge_departmentcloudpolicy_changelist')
        self.client.force_login(self.staff)
        self.assertNotEqual(self.client.get(url).status_code,200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code,200)

    def test_post_consent_requires_staff_and_is_not_sticky(self):
        self.client.force_login(self.user)
        with patch('knowledge.views.ask_with_diagnostics',return_value=(LOCAL,[],{})) as fn:
            self.client.post(reverse('home'),{'action':'ask','question':Q,'rag_cloud_consent':'1'})
            self.assertNotIn('cloud_consent',fn.call_args.kwargs)
        self.client.force_login(self.admin)
        with patch('knowledge.views.ask_with_diagnostics',return_value=(CLOUD,[],{})) as fn:
            self.client.post(reverse('home'),{'action':'ask','question':Q,'rag_cloud_consent':'1','rag_fresh':'1'})
            self.assertEqual(fn.call_args.kwargs,{'cloud_consent':True,'bypass_cache':True,'detailed':True})
            self.client.post(reverse('home'),{'action':'ask','question':Q})
            self.assertNotIn('cloud_consent',fn.call_args.kwargs)

    @override_settings(RAG_ACL_ALLOW_REMOTE_MODELS=True)
    def test_legacy_global_switch_cannot_override_new_cloud_policy(self):
        DepartmentCloudPolicy.objects.filter(department=self.it).update(allow_rag=False)
        result,_,d=self.run_query();self.assertEqual(result,LOCAL);self.assertFalse(d['routing']['cloud_allowed']);self.http.assert_not_called()

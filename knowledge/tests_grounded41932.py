import json
from unittest import TestCase
from django.test import override_settings
from .grounded41932 import prepare, resolve, REFUSE, ACTIVE
from .tests_lab4191 import LabFixture
from .benchmark import execute
from .rag import ask_with_diagnostics
from .models import AnswerCache, BenchmarkRun
from .labjobs import work

QUESTION = 'Jaki jest maksymalny czas pierwszej reakcji na incydent P2?'
SLA = 'P2 — awaria serwera. Pierwsza reakcja: do 23 minut. Rozwiązanie do 9 godzin.'


class Facts(TestCase):
    def test_sla(self):
        facts, short = prepare(QUESTION, [SLA.replace('P2','P1'), SLA])
        self.assertEqual(list(short), [2])
        self.assertEqual(facts[0].value, '23 minut')
        answer, info = resolve('{"answer":"23 minut","source":2}', facts)
        self.assertIn('23 minut',answer)
        self.assertNotIn('9 godzin',answer)
        self.assertTrue(answer.endswith('[2]'))
        self.assertEqual(info['mode'],'model')

    def test_mismatch_and_missing(self):
        facts, _ = prepare(QUESTION, ['P2 — inne dane.',SLA])
        for raw in ['{"answer":"23 minut","source":1}', '{"answer":"23 minut"}']:
            answer, info = resolve(raw,facts)
            self.assertEqual(info['mode'],'repair')
            self.assertTrue(answer.endswith('[2]'))

    def test_unsupported_value(self):
        facts, _ = prepare(QUESTION, [SLA])
        for raw in ['[2]', '{"answer":"9 godzin","source":1}', '{"answer":"23 godzin","source":1}', '{}']:
            answer, info = resolve(raw,facts)
            self.assertEqual(info['mode'],'quote')
            self.assertNotIn('godzin',answer)
            self.assertIn('23 minut',answer)

    def test_conflict(self):
        facts, _ = prepare(QUESTION, [SLA,SLA.replace('23','42')])
        self.assertEqual(resolve('{"answer":"23 minut","source":1}',facts)[0], REFUSE)

    def test_wrong_priority(self):
        for text in [SLA.replace('P2','P4'), 'P2: rozwiązanie do 9 godzin.', '']:
            self.assertFalse(prepare(QUESTION,[text])[0])

    def test_cross_document(self):
        facts, _ = prepare(QUESTION,['P2 — awaria.','Pierwsza reakcja: do 23 minut.'])
        self.assertEqual(facts, [])

    def test_no_invented_citation(self):
        facts, _ = prepare(QUESTION, [SLA,SLA])
        self.assertEqual(resolve('{"answer":"23 minut","source":6}',facts)[0], REFUSE)

    def test_explicit_abstention(self):
        facts, _ = prepare(QUESTION, [SLA])
        self.assertEqual(resolve('{"answer":"","source":0}',facts)[0], REFUSE)

    def test_clock(self):
        facts,_ = prepare('Od której do której trwa okno serwisowe?', ['Okno serwisowe trwa 10:15–12:45.'])
        self.assertEqual(facts[0].value,'10:15–12:45')

    def test_different_code(self):
        facts, _ = prepare('Kto odpowiada za serwer DB-123?', ['Za serwer DB-124 odpowiada dział IT.'])
        self.assertEqual(facts, [])

    def test_priority(self):
        facts,_ = prepare('Jaki priorytet ma utrata służbowego laptopa lub telefonu?',
                          ['Utrata urządzenia służbowego jest incydentem P4.','Telefon służbowy.'])
        self.assertEqual(resolve('[2]',facts)[0], 'Utrata urządzenia służbowego jest incydentem P4. [1]')


@override_settings(OLLAMA_EMBED_MODEL='lab-local', RAG_ADVANCED_ENABLED=True, RAG_GROUNDED=True)
class LocalTests(LabFixture):
    def setUp(self):
        super().setUp()
        self.chunk.text = 'Informacje techniczne. '*50 + SLA
        self.chunk.save()
        self.ollama.return_value={'message':{'content':json.dumps({'answer':'23 minut','source':1})}}

    def test_production_and_compression(self):
        result, sources, diag = ask_with_diagnostics(self.user,QUESTION,detailed=True)
        self.assertIn('23 minut', result)
        self.assertEqual(diag['grounded']['mode'],'model')
        self.assertLess(diag['grounded']['sent_chars'], len(self.chunk.text))
        payload=self.ollama.call_args.args[1]
        self.assertIn('answer',payload['format']['required'])
        self.assertEqual(payload['messages'][1]['content'],diag['logical_prompt'])
        self.assertNotIn('9 godzin',diag['llm_context'])
        self.assertIsNone(ACTIVE.get())
        self.api.assert_not_called()

    def test_labels_never_sent(self):
        case=dict(q=QUESTION,terms='UNSEEN-999',kind='manual',doc=self.doc.pk)
        row=execute(self.user,case)
        self.assertNotIn('UNSEEN-999',str(self.ollama.call_args))
        self.assertFalse(row['ok'])
        self.assertFalse(row['in_prompt'])
        self.assertIn('23 minut',row['answer'])

    def test_panel(self):
        self.chunk.text=self.text
        self.chunk.save()
        self.client.post('/quality/',{'action':'start','limit':'5'})
        run=BenchmarkRun.objects.latest('pk')
        work(run.pk)
        self.assertContains(self.client.get('/quality/'),'Cytat zastępczy')
        self.assertContains(self.client.get('/quality/?export=csv'),'grounding')

    @override_settings(RAG_GROUNDED=False)
    def test_switch(self):
        self.ollama.return_value={'message':{'content':'Treść [1]'}}
        answer, _, diag = ask_with_diagnostics(self.user,QUESTION)
        self.assertNotIn('grounded',diag)
        self.assertNotIn('format',self.ollama.call_args.args[1])
        self.assertEqual(answer,'Treść [1]')

    def test_missing_not_cached(self):
        self.ollama.return_value={'message':{'content':'{"answer":"","source":0}'}}
        self.assertEqual(ask_with_diagnostics(self.user,QUESTION)[0],REFUSE)
        self.assertFalse(AnswerCache.objects.exists())

    def test_scope_reset_after_error(self):
        self.ollama.side_effect = RuntimeError('test')
        with self.assertRaises(RuntimeError):
            ask_with_diagnostics(self.user, QUESTION)
        self.assertIsNone(ACTIVE.get())

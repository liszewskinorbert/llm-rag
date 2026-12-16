from io import StringIO
from unittest.mock import patch
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings
from . import morphology as m
from .ranking import rank_chunks, morphology_scores
from .tests_ranking_v414 import chunk
from .tests_lab4191 import LabFixture
from .models import BenchmarkRun


def transform(token):
    return {'haseł':'hasło','hasła':'hasło','hasło':'hasło'}.get(token)


class Lemmas(SimpleTestCase):
    def test_inflected_only(self):
        docs = [chunk(0,'Reguły haseł',[0,1])]
        self.assertFalse(rank_chunks('hasło',[1,0],docs))
        result = rank_chunks('hasło',[1,0],docs,lemma=transform)
        self.assertGreater(result[0][3]['morph_bm25'],0)
        self.assertEqual(docs[0].text,'Reguły haseł')

    def test_exact_wins(self):
        docs = [chunk(0,'Hasła',[1,0]),chunk(1,'Hasło',[1,0])]
        self.assertEqual(rank_chunks('hasło',[1,0],docs,lemma=transform)[0][2],docs[1])

    def test_code(self):
        docs = [chunk(0,'Hasła HD-08',[1,0]),chunk(1,'Haseł HD-07',[0,1])]
        result = rank_chunks('hasło HD-07',[1,0],docs,lemma=transform)
        self.assertEqual([x[2] for x in result],docs[1:])
        self.assertFalse(rank_chunks('hasło HD-07',[1,0],docs[:1],lemma=transform,min_similarity=1.1))

    def test_no_change(self):
        docs = [chunk(0,'hasło',[1,0])]
        self.assertEqual(morphology_scores('hasło',docs,transform),[0.0])

    def test_optional(self):
        with patch.object(m,'_load',return_value=(None,'brak')),m.mode('on'):
            self.assertIsNone(m.state()[0])
            with self.assertRaises(CommandError):
                call_command('rag419','--user','tester','--morfeusz','on')
        with patch.object(m,'_load',side_effect=AssertionError),m.mode('off'):
            self.assertIsNone(m.state()[0])

    def test_real_dictionary(self):
        with m.mode('on'):
            fn, label=m.state()
            if fn is None:
                self.skipTest('Brak opcjonalnego słownika')
            for form,base in [('haseł','hasło'),('drukarkami','drukarka'),('urządzeń','urządzenie'),
                              ('użytkownikowi','użytkownik'),('zresetował','zresetować')]:
                self.assertEqual(fn(form),base)
            for code in ('p1','hd-07','vpn','mfa','192.168.1.1','edyty','kartami'):
                self.assertIsNone(fn(code))
            out=StringIO()
            call_command('morfeusz_check',stdout=out)
            self.assertIn('haseł → hasło',out.getvalue())


@override_settings(OLLAMA_EMBED_MODEL='lab-local',RAG_ADVANCED_ENABLED=True)
class Compare(LabFixture):
    def test_ab(self):
        args=['rag419','--user',self.user.username,'--retrieval-only','--morfeusz']
        call_command(*args,'off',stdout=StringIO())
        base=BenchmarkRun.objects.latest('pk')
        self.assertEqual(base.config['morfeusz2'],'wyłączony')
        with patch.object(m,'_load',return_value=(object(),'test')),patch.object(m,'lemma',transform):
            call_command(*args,'on','--repeat',str(base.pk),stdout=StringIO())
        current=BenchmarkRun.objects.latest('pk')
        self.assertEqual(current.baseline,base.pk)
        self.assertEqual(current.cases,base.cases)
        self.assertEqual(current.config['morfeusz2'],'test')
        self.ollama.assert_not_called()

    def test_cache(self):
        from .rag import _cache_key
        from .ai_providers import ai_scope, local_test_scope
        with ai_scope(self.user),local_test_scope(),patch.object(m,'_load',return_value=(object(),'test')):
            with m.mode('off'):
                a=_cache_key(self.user,'drukarka')
            with m.mode('on'):
                self.assertNotEqual(a,_cache_key(self.user,'drukarka'))

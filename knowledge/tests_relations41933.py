import json
from types import SimpleNamespace
from unittest import TestCase
from .grounded41932 import generate, REFUSE
from .relations41933 import focus, preserve


def simulate(question, chunks, reply=None):
    diagnostics={'llm_context':''}
    def call(*args, **kwargs):
        return {'message': {'content':json.dumps(reply or {'answer':'','source':0})}}
    answer = generate({'options':{}},question,chunks,diagnostics,call)
    return answer, diagnostics['grounded']


class RelationTests(TestCase):
    def test_priority(self):
        question='Jaki priorytet ma problem z VPN przez 20 minut u czterech lokalizacji?'
        text='Problem z VPN przez 20 minut w kilku lokalizacjach oznacz jako P4.'
        result,info=simulate(question,[text])
        self.assertIn('P4',result)
        self.assertEqual(info['mode'],'quote')

    def test_wrong_window(self):
        q='Jaki priorytet ma awaria systemu płac w 10 minut przez trzy osoby?'
        text='Jeśli trzy osoby zgłoszą awarię systemu płac w 30 minut, priorytet to P3.'
        self.assertEqual(simulate(q,[text])[0],REFUSE)

    def test_wrong_count(self):
        q='Jaki priorytet ma awaria systemu płac w 10 minut przez trzy osoby?'
        text='Jeśli dwie osoby zgłoszą awarię systemu płac w 10 minut, priorytet to P3.'
        self.assertEqual(simulate(q,[text])[0],REFUSE)

    def test_conflict(self):
        q='Który zespół przyjmuje zgłoszenia błędów portalu księgowego?'
        text='Zgłoszenia błędów portalu księgowego przekaż do zespołu Delta.'
        result, info=simulate(q,[text,text.replace('Delta','Beta')],{'answer':'Delta','source':1})
        self.assertEqual(result,REFUSE)
        self.assertIn('Sprzeczne',info['reason'])

    def test_category(self):
        q='Jaką kategorię wybrać w portalu dla reklamacji faktury?'
        t='Reklamacje faktury. Wybierz w portalu kategorię „Rozliczenia”.'
        result,info=simulate(q,['Kategorie ogólne',t])
        self.assertIn('Rozliczenia',result)
        self.assertTrue(result.endswith('[2]'))
        self.assertIn('odmowę',info['reason'])

    def test_transfer(self):
        q='Do kogo recepcja przekazuje zgłoszenie uszkodzenia windy?'
        t='Recepcja przekazuje zgłoszenie uszkodzenia windy do Administracji.'
        self.assertEqual(simulate(q,[t])[0],t+' [1]')

    def test_list(self):
        q='Jakie trzy informacje zapisać w zgłoszeniu awarii windy?'
        t='Awaria windy. W zgłoszeniu zapisz numer, datę i piętro.'
        self.assertIn('numer, datę i piętro',simulate(q,[t])[0])
        self.assertEqual(simulate(q,[t.replace('numer, ','')])[0],REFUSE)

    def test_preserve(self):
        q='Jaki priorytet ma awaria serwera poczty?'
        items=[(0,0,SimpleNamespace(text=t),{}) for t in
               ['Poczta','Serwer','Awaria serwera poczty jest incydentem P4.']]
        out=preserve(q,items,items[:2])
        self.assertEqual(out,[items[2],items[0]])

    def test_no_candidates(self):
        answer,info=simulate('Jaki priorytet ma brak łączności?',['Nie określono.'])
        self.assertFalse(info['called'])
        self.assertEqual(answer,REFUSE)

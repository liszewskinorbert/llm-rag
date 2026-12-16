"""Plan odpowiedzi zależy tylko od pytania, nigdy od wzorca."""
import re
from contextlib import contextmanager
from contextvars import ContextVar
from .advanced_rag import plain
from .ranking import _scope

CAPS = {'IDENTIFIER':1,'EXTRACTION':1,'FACT':2,'PROCEDURE':3,
        'DETAILED':5,'COMPARISON':8,'SUMMARY':12}
INSTRUCTIONS = {
    'IDENTIFIER':'Podaj wyłącznie żądany kod albo nazwę i numer źródła.',
    'EXTRACTION':'Przepisz tylko brakujący tekst z pasującego cytatu i dopisz numer źródła. Nie analizuj problemu.',
    'FACT':'Odpowiedz krótko. Zachowaj dokładną nazwę, liczbę i jednostkę podaną w źródle.',
    'PROCEDURE':'Wypisz po kolei wymagane czynności i ich warunki. Przy każdym kroku wskaż źródło.',
    'DETAILED':'Uwzględnij każdy element pytania. Zachowaj nazwy i kolejność ze źródła.',
    'COMPARISON':'Porównaj osobno każdy wskazany przypadek. Podaj przypisy przy różnicach.',
    'SUMMARY':'Podsumuj istotne fakty w punktach z przypisami.'
}


def intent(question):
    q = plain(question)
    scope = _scope(question)
    if '[…]' in q or '[...]' in q:
        return 'EXTRACTION'
    if scope=='comparison' or re.search(r'\broznic\w* miedzy',q):
        return 'COMPARISON'
    if scope=='broad' or re.search(r'\b(podsumuj|stresc)\b',q):
        return 'SUMMARY'
    if re.search(r'\b(co (?:nalezy )?zrobic|jak (?:postapic|postepowac|zglosic|rozwiazac|obsluzyc|przeprowadzic)|krok po kroku|jakie kroki)\b',q):
        return 'PROCEDURE'
    if re.search(r'\b(wymien|opisz|jakie informacje|jakie trzy|zarowno)\b',q):
        return 'DETAILED'
    if re.search(r'\b(jaki kod|jaki identyfikator|jaka jest nazwa|jak nazywa sie|ktora procedure|numer procedury)\b',q):
        return 'IDENTIFIER'
    return 'DETAILED' if scope=='detailed' and len(q.split())>12 else 'FACT'


def compact(question, selected):
    mode=intent(question)
    if mode=='EXTRACTION':
        parts=re.split(r'\[(?:…|\.{3})\]',question.partition('„')[2].partition('”')[0])
        if len(parts)==2 and any(parts):
            pattern=r'.{1,60}?'.join(re.escape(' '.join(t.split())) for t in parts)
            selected=sorted(selected,key=lambda item: not re.search(pattern,' '.join(item[2].text.split()),re.I))
    return selected[:CAPS[mode]]


_calls=ContextVar('ollama4191',default=None)


@contextmanager
def collect():
    calls=[]
    token=_calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)


def record(data,options):
    calls=_calls.get()
    if calls is None:
        return
    duration=data.get('eval_duration')
    count=data.get('eval_count')
    ns=data.get('prompt_eval_duration')
    first = not calls
    calls.append(dict(prompt_tokens=data.get('prompt_eval_count'),output_tokens=count,
                      prompt_ms=round(ns/1e6,1) if ns is not None else None,
                      tps=round(count*1e9/duration,2) if duration and count is not None else None,
                      context_limit=options.get('num_ctx'),done_reason=data.get('done_reason')))
    if first:
        calls[0]['_first'] = (data.get('message') or {}).get('content', '')

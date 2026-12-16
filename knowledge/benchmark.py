"""Lokalny generator prób oraz jawne metryki kontrolne RAG 4.19."""
import re
import statistics
import time
from itertools import zip_longest
from .ai_providers import ai_scope, local_test_scope, embedding_identifier, llm_identifier, configuration_signature
from .department_acl import department_filter
from . import morphology
from .models import Document, BenchmarkRun, EvaluationCase
from .rag import ask_with_diagnostics
from .routing_core import canonical_hash, contains_potential_secret
from .error_diagnostics import classify, aggregate

WORD = re.compile(r'(?u)\b\w+(?:[-./]\w+)*\b')
CITE = re.compile(r'\[(\d{1,8})\]')
STOP = set('jest oraz nie przez przed tylko podczas jeżeli należy przypadku który która można które tego także między jeśli zgodnie jego być aby lub się dla jako przy zostać'.split())


def snapshot(user):
    with ai_scope(user), local_test_scope():
        embed = embedding_identifier()
        config = dict(morfeusz2=morphology.state()[1], model=llm_identifier(), embedding=embed, revision=configuration_signature())
    docs = Document.objects.filter(department_filter(user), status='ready', embedding_model=embed).order_by('pk')
    versions = list(docs.values_list('pk', 'index_revision', 'department_id'))
    return docs, canonical_hash(versions), config


def gaps(doc):
    """Próby odtworzenia faktu z cytatu, bez kopiowania odpowiedzi do pytania."""
    seen = set()
    deferred = []
    for chunk_id, chunk in doc.chunks.order_by('position').values_list('pk', 'text'):
        for line in re.split(r'\n+|(?<=[.!?])\s+', chunk):
            line = ' '.join(line.split()).strip('#* -')
            if len(line) < 30 or contains_potential_secret(line) or '@' in line:
                continue
            words = list(WORD.finditer(line))
            if len(words) < 5:
                continue
            def priority(m):
                w = m.group()
                return (any(c.isdigit() for c in w), w.isupper(), len(w))
            first = True
            for match in sorted(words, key=priority, reverse=True):
                value = match.group()
                if value.casefold() in STOP or (len(value) < 4 and not value.isupper() and not any(c.isdigit() for c in value)):
                    continue
                left, right = line[:match.start()][-115:], line[match.end():][:115]
                if len(value)>55 or value.casefold() in (left+' '+right).casefold():
                    continue
                mask = left+'[…]' + right
                key = (mask.casefold(), value.casefold())
                if key in seen:
                    continue
                seen.add(key)
                item = dict(q=f'Jakiego wyrazu lub oznaczenia brakuje w cytacie „{mask}”? Podaj dokładną treść luki i przypis [n].',
                           terms=value, doc=doc.pk, ref_chunk=chunk_id, kind='luka')
                if first:
                    yield item
                    first = False
                elif len(deferred)<200:
                    deferred.append(item)
    yield from deferred


def unique(stream, limit):
    seen = set()
    for item in stream:
        if item and item['q'].casefold() not in seen:
            seen.add(item['q'].casefold())
            yield item
            if len(seen) >= limit:
                return


def generate(docs, limit):
    streams = [gaps(d) for d in docs.only('pk')]
    return list(unique((item for group in zip_longest(*streams) for item in group), limit))


def manual(user, limit):
    return [dict(q=c.question, terms=c.expected_terms, doc=c.expected_document_id, kind='ręczne')
            for c in EvaluationCase.objects.filter(owner=user, enabled=True).order_by('pk')[:limit]]


def tokens(s):
    return {w.casefold() for w in WORD.findall(CITE.sub(' ', s))}


def score(case, answer, sources, context):
    expected = [v.strip().casefold() for v in case['terms'].split(';') if v.strip()]
    cited = {int(n) for n in CITE.findall(answer)}
    mapping = {s['number']:s['document_id'] for s in sources}
    ids = list(mapping.values())
    target = case['doc']
    hit = target in ids[:5] if target else None
    top = bool(ids and ids[0] == target) if target else None
    valid = bool(cited) and cited <= mapping.keys() and (
        not target or any(mapping[i] == target for i in cited))
    body = ' '.join(CITE.sub('', answer).casefold().split())
    matched = [bool(re.search(r'(?<!\w)'+re.escape(x)+r'(?!\w)',body)) for x in expected]
    missing = [v for v, ok in zip(expected,matched) if not ok]
    # Kontrola liczb pomija numery przypisów. Jest to sygnał do przeglądu.
    numbers = {v for v in tokens(answer) if any(c.isdigit() for c in v)}
    suspicious = sorted(numbers - tokens(context))
    negation = any(re.search(r'\bnie\s+(?:\w+\s+){0,2}'+re.escape(v)+r'\b',body) for v in expected)
    cited_text = ' '.join(s.get('excerpt','') for s in sources if s['number'] in cited).casefold()
    unsupported = [v for v in expected if v not in cited_text]
    bad_order = case.get('kind') == 'demo' and expected and expected[0] == 'rejestracja' and not missing and (
        not body.index('rejestracja') < body.index('diagnoza') < body.index('eskalacja'))
    if expected == ['@brak']:
        refused = bool(re.search(r'nie znalazłem odpowiedzi|brak (?:informacji|danych|podstaw)|nie (?:ma|zawiera|znaleziono) (?:informacji|danych|odpowiedzi)|nie wynika z',body))
        return dict(ok=refused and not suspicious, coverage=None, missing=[], hit=None, top=None,
                    cite=None, numbers=suspicious, negation=False, unsupported=[],bad_order=False)
    ok = not unsupported and not bad_order and bool(expected) and not missing and hit is not False and valid and not suspicious and not negation
    return dict(ok=ok, coverage=round(100*sum(matched)/len(expected)) if expected else 0,
                unsupported=unsupported, bad_order=bad_order, missing=missing, hit=hit, top=top, cite=valid, numbers=suspicious, negation=negation)


def execute(user, case, cloud=False):
    start = time.perf_counter()
    try:
        from .compact419 import collect
        with collect() as calls:
            answer, sources, diag = ask_with_diagnostics(user, case['q'], evaluation=True,
                bypass_cache=True, detailed=True, cloud_consent=cloud)
        raw = calls[0].pop('_first', None) if calls else diag.get('first_cloud')
        route = diag['routing']
        row = score(case, answer, sources, diag.get('llm_context',''))
        row.update(answer=answer, sources=[{k:s.get(k) for k in ('number','document_id','filename','page_number','chunk_id')} for s in sources],
                   model=route['actual_model'], provider=route['actual_provider'],
                   search=diag['search_ms'], generation=diag['generation_ms'],
                   warnings=diag.get('quality',{}).get('warnings',[]), error='')
        trace = diag.get('advanced_trace', {})
        if 'candidates' in trace:
            row['retrieval_candidates'] = [{k: c.get(k) for k in ('document_id', 'chunk_id')} for c in trace['candidates']]
        evidence = case.get('evidence')
        candidates = [s for s in sources if not case['doc'] or s['document_id']==case['doc']]
        def norm(t):
            return ' '.join(t.casefold().split())
        values = [norm(t) for t in case['terms'].split(';') if t.strip()]
        found = (any(norm(evidence) in norm(s['excerpt']) for s in candidates) if evidence else
                 all(any(re.search(r'(?<!\w)'+re.escape(v)+r'(?!\w)',norm(s['excerpt'])) for s in candidates)
                     for v in values))
        if values == ['@brak']:
            found = None
        row.update(context=diag.get('llm_context',''), intent=diag.get('intent',''),
                   present=found, calls=calls, before=diag.get('before_compact'),
                   count=len(sources),**(calls[-1] if calls else {}))
        if 'grounded' in diag:
            g = diag['grounded']
            sent = diag.get('sent_sources', {})
            texts = [norm(sent.get(s['number'], '')) for s in candidates]
            in_prompt = None if values == ['@brak'] else all(
                any(re.search(r'(?<!\w)' + re.escape(v) + r'(?!\w)', text) for text in texts)
                for v in values)
            row.update(ground_reason=g.get('reason',''), grounding=g['label'], grounding_mode=g['mode'], confidence=g['confidence'],
                       quote=g.get('evidence',''), original_chars=g['original_chars'],
                       sent_chars=g['sent_chars'], in_prompt=in_prompt)
            if not g['called']:
                row.update(model='', provider='lokalnie bez LLM')
        if diag.get('citation_retry'):
            row['first_citation'] = diag['citation_retry']
            row['citation_retry_used'] = bool(diag.get('citation_retry_used'))
        if diag.get('citation_retry_failed'):
            row.update(ok=False, error=answer)
        if evidence and not found:
            row['ok']=False
        if calls and calls[-1].get('done_reason')=='length':
            row.update(ok=False,error='Osiągnięty limit generowania')
        if cloud and row['provider'] != 'openai':
            row.update(ok=False, error='Brak wyniku OpenAI. '+route.get('reason',''))
        if route.get('answer_incomplete'):
            row.update(ok=False, error='Odpowiedź niekompletna')
        from .audit41941 import inspect_first
        inspect_first(case, row, diag, sources, raw)
    except Exception as exc:
        row = dict(ok=False, error=type(exc).__name__, provider='error', model='')
    if row['error']:
        reason = 'Błąd wykonania'
    elif row['ok']:
        reason = 'Zaliczono'
    elif case['doc'] and not any(s['document_id']==case['doc'] for s in row['sources']):
        reason = 'Nie wybrano dokumentu'
    elif row['present'] is False:
        reason = 'Brak wzorca w kontekście'
    elif row['missing'] or row['numbers'] or row['negation'] or row.get('bad_order'):
        reason = 'Sprawdź treść odpowiedzi'
    elif row['cite'] is False or row['unsupported']:
        reason = 'Sprawdź przypisy'
    else:
        reason = 'Sprawdź odmowę'
    row['reason'] = reason
    row['elapsed'] = round((time.perf_counter()-start)*1000)
    result = dict(case, **row)
    result['diagnostics4192'] = classify(result)
    return result


def summary(run):
    rows = run.rows
    def avg(key, scale=1):
        values = [r[key] for r in rows if r.get(key) is not None]
        return round(statistics.mean(values)*scale,1) if values else None
    return dict(diagnostics=[] if run.config.get('mode') == 'Retrieval' else aggregate(rows), n=len(rows), passed=sum(r['ok'] for r in rows), rate=avg('ok',100),
                errors=sum(bool(r['error']) for r in rows), coverage=avg('coverage'),
                in_prompt=avg('in_prompt',100), present=avg('present',100), tps=avg('tps'), top=avg('top',100), hit=avg('hit',100), cite=avg('cite',100),
                search=avg('search'), generation=avg('generation'), elapsed=avg('elapsed'),
                models=', '.join(sorted({r['model'] for r in rows if r['model']})))


def previous(run):
    return BenchmarkRun.objects.filter(owner=run.owner, pk__lt=run.pk, state='done',
        suite=run.suite, corpus=run.corpus).order_by('-pk').first()


def compare(run, base):
    if not base or base.owner_id != run.owner_id or run.suite != base.suite or run.corpus != base.corpus:
        return None
    pairs = list(zip(run.rows, base.rows))
    return dict(base=base.pk, lost=[i for i,(r,b) in enumerate(pairs,1) if b['ok'] and not r['ok']],
                gained=[i for i,(r,b) in enumerate(pairs,1) if r['ok'] and not b['ok']],
                delta=sum(int(r['ok'])-int(b['ok']) for r,b in pairs))

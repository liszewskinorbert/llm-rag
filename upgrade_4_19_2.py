#!/usr/bin/env python3
"""Upgrade RAG 4.19.1 -> 4.19.2. Run from project root, with server/workers stopped."""
import argparse
import hashlib
import shutil
import sys
import subprocess
from datetime import datetime
from pathlib import Path

PAYLOAD = {'knowledge/error_taxonomy.py': (None,
                                 '"""Stable diagnostic codes; signals are not semantic ground truth."""\n'
                                 'TAXONOMY = {\n'
                                 "    'E001': ('Wyszukiwanie', 'Nie odnaleziono dokumentu w zarejestrowanych "
                                 "kandydatach', 'Sprawdź indeks, embeddingi i ranking.'),\n"
                                 "    'E002': ('Wyszukiwanie', 'Nie odnaleziono wzorcowego fragmentu', 'Sprawdź "
                                 "chunking i ranking.'),\n"
                                 "    'E003': ('Kontekst', 'Brak wymaganego źródła lub wzorca w kontekście', 'Sprawdź "
                                 "selekcję, limity i kompaktowanie.'),\n"
                                 "    'E004': ('Odpowiedź', 'Brak oczekiwanych elementów odpowiedzi', 'Sprawdź "
                                 "kompletność odpowiedzi i wzorzec.'),\n"
                                 "    'E005': ('Odpowiedź', 'Odpowiedź wymaga weryfikacji', 'Porównaj odpowiedź ze "
                                 "źródłem.'),\n"
                                 "    'E006': ('Odpowiedź', 'Podejrzane liczby lub kody spoza kontekstu', 'Zweryfikuj "
                                 "wartości ze źródłami.'),\n"
                                 "    'E007': ('Cytowania', 'Niepoprawne lub niezgodne cytowanie', 'Sprawdź przypisy i "
                                 "cytowane fragmenty.'),\n"
                                 "    'E008': ('Cytowania', 'Brak wymaganego przypisu', 'Sprawdź format "
                                 "odpowiedzi.'),\n"
                                 "    'E009': ('Odmowa', 'Możliwa nieuzasadniona odmowa', 'Sprawdź pytanie i dostępny "
                                 "kontekst.'),\n"
                                 "    'E010': ('Odmowa', 'Nie rozpoznano wymaganej odmowy', 'Sprawdź reguły odmowy i "
                                 "treść odpowiedzi.'),\n"
                                 "    'E011': ('Generowanie', 'Limit generowania', 'Sprawdź limit tokenów i długość "
                                 "odpowiedzi.'),\n"
                                 "    'E012': ('Wykonanie', 'Błąd wykonania lub brak wyniku dostawcy', 'Sprawdź logi, "
                                 "dostępność modelu i konfigurację.'),\n"
                                 "    'E013': ('Interpretacja', 'Niezgodność oczekiwanej i wykrytej intencji', "
                                 "'Sprawdź klasyfikator pytania.'),\n"
                                 "    'E014': ('Bezpieczeństwo', 'Odmowa dostępu lub sygnał ACL', 'Sprawdź "
                                 "uprawnienia; odmowa nie oznacza wycieku.'),\n"
                                 "    'E015': ('Odpowiedź', 'Możliwe zaprzeczenie wzorcowi', 'Zweryfikuj znaczenie i "
                                 "negację.'),\n"
                                 "    'E016': ('Wykonanie', 'Przekroczony limit czasu', 'Sprawdź opóźnienie usług i "
                                 "timeout.'),\n"
                                 "    'E017': ('Konfiguracja', 'Niezgodność konfiguracji lub dostawcy', 'Sprawdź "
                                 "model, politykę i trasowanie.'),\n"
                                 "    'E018': ('Odpowiedź', 'Niepoprawny format lub kolejność', 'Sprawdź schemat i "
                                 "kolejność kroków.'),\n"
                                 '}\n'),
 'knowledge/error_diagnostics.py': (None,
                                    '"""Derive explainable signals from benchmark observations, including legacy '
                                    'rows."""\n'
                                    'import re\n'
                                    'from collections import Counter\n'
                                    'from .error_taxonomy import TAXONOMY\n'
                                    '\n'
                                    "REFUSAL = re.compile(r'nie znalazłem odpowiedzi|brak "
                                    '(?:informacji|danych|podstaw|zaindeksowanych dokumentów)|nie '
                                    "(?:ma|zawiera|znaleziono) (?:informacji|danych|odpowiedzi)|nie wynika z', re.I)\n"
                                    '\n'
                                    '\n'
                                    'def classify(row):\n'
                                    '    codes = []\n'
                                    '    def add(code):\n'
                                    '        if code not in codes:\n'
                                    '            codes.append(code)\n'
                                    "    error = str(row.get('error') or '')\n"
                                    "    answer = row.get('answer') or ''\n"
                                    "    negative = str(row.get('terms','')).strip().casefold() == '@brak'\n"
                                    "    target = row.get('doc')\n"
                                    "    ref = row.get('ref_chunk')\n"
                                    "    sources = row.get('sources')\n"
                                    "    candidates = row.get('retrieval_candidates')\n"
                                    "    selected_ids = {s.get('chunk_id') for s in sources or []}\n"
                                    "    selected_docs = {s.get('document_id') for s in sources or []}\n"
                                    '    if error:\n'
                                    '        lower = error.casefold()\n'
                                    "        if 'permission' in lower:\n"
                                    "            add('E014')\n"
                                    "        elif 'timeout' in lower or 'timed out' in lower:\n"
                                    "            add('E016')\n"
                                    "        elif 'limit generowania' in lower or row.get('done_reason') == 'length':\n"
                                    "            add('E011')\n"
                                    "        elif 'brak wyniku openai' in lower or 'configuration' in lower or "
                                    "'improperlyconfigured' in lower:\n"
                                    "            add('E017')\n"
                                    "        elif 'niekompletna' in lower:\n"
                                    "            add('E004')\n"
                                    '        else:\n'
                                    "            add('E012')\n"
                                    "    if row.get('done_reason') == 'length':\n"
                                    "        add('E011')\n"
                                    "    if not row.get('ok') and (not error or sources is not None):\n"
                                    '        if not negative and sources is not None:\n'
                                    '            if target and target not in selected_docs:\n'
                                    "                if candidates is not None and not any(c.get('document_id') == "
                                    'target for c in candidates):\n'
                                    "                    add('E001')\n"
                                    '                else:\n'
                                    "                    add('E003')\n"
                                    "            elif ref and row.get('present') is False and ref not in selected_ids "
                                    'and candidates is not None:\n'
                                    "                add('E003' if any(c.get('chunk_id') == ref for c in candidates) "
                                    "else 'E002')\n"
                                    "            if row.get('present') is False and not any(c in codes for c in "
                                    "('E001','E002','E003')):\n"
                                    "                add('E003')\n"
                                    '        if negative:\n'
                                    '            if not REFUSAL.search(answer):\n'
                                    "                add('E010')\n"
                                    '        else:\n'
                                    "            if row.get('missing'):\n"
                                    "                add('E004')\n"
                                    "            if row.get('cite') is False:\n"
                                    "                add('E007' if re.search(r'\\[\\d+\\]',answer) else 'E008')\n"
                                    "            if row.get('unsupported'):\n"
                                    "                add('E007')\n"
                                    "            if REFUSAL.search(answer) and row.get('present') is True:\n"
                                    "                add('E009')\n"
                                    "        if row.get('numbers'):\n"
                                    "            add('E006')\n"
                                    "        if row.get('negation'):\n"
                                    "            add('E015')\n"
                                    "        if row.get('bad_order'):\n"
                                    "            add('E018')\n"
                                    "        if row.get('expected_intent') and row.get('intent') and "
                                    "row['expected_intent'] != row['intent']:\n"
                                    "            add('E013')\n"
                                    '        if not codes:\n'
                                    "            add('E005')\n"
                                    '    return [dict(code=c, stage=TAXONOMY[c][0], label=TAXONOMY[c][1], '
                                    'recommendation=TAXONOMY[c][2],\n'
                                    "                 certainty='techniczny' if c in "
                                    "('E011','E012','E014','E016','E017') else 'sygnał') for c in codes]\n"
                                    '\n'
                                    '\n'
                                    'def diagnostics(row):\n'
                                    "    return row.get('diagnostics4192', classify(row))\n"
                                    '\n'
                                    '\n'
                                    'def aggregate(rows):\n'
                                    "    counts = Counter(d['code'] for row in rows for d in diagnostics(row))\n"
                                    '    return [dict(code=c, count=n, stage=TAXONOMY[c][0], label=TAXONOMY[c][1], '
                                    'recommendation=TAXONOMY[c][2])\n'
                                    '            for c,n in sorted(counts.items(), key=lambda item:(-item[1], '
                                    'item[0]))]\n'),
 'knowledge/tests_lab4192.py': (None,
                                'import unittest\n'
                                'from .error_diagnostics import classify, aggregate\n'
                                '\n'
                                '\n'
                                'class ErrorDiagnosticsTests(unittest.TestCase):\n'
                                '    def codes(self, **row):\n'
                                "        return [d['code'] for d in classify(dict({'ok': False}, **row))]\n"
                                '\n'
                                '    def test_pass(self):\n'
                                '        self.assertEqual(self.codes(ok=True), [])\n'
                                '\n'
                                '    def test_retrieval_vs_selection(self):\n'
                                '        self.assertEqual(self.codes(doc=2, sources=[], retrieval_candidates=[]), '
                                "['E001'])\n"
                                '        self.assertEqual(self.codes(doc=2, sources=[], '
                                "retrieval_candidates=[{'document_id':2}]), ['E003'])\n"
                                "        self.assertEqual(self.codes(doc=2, sources=[]), ['E003'])\n"
                                '\n'
                                '    def test_chunk(self):\n'
                                '        row=dict(doc=2, ref_chunk=9, present=False, '
                                "sources=[{'document_id':2,'chunk_id':8}])\n"
                                "        self.assertEqual(self.codes(**row, retrieval_candidates=[]), ['E002'])\n"
                                "        self.assertEqual(self.codes(**row, retrieval_candidates=[{'chunk_id':9}]), "
                                "['E003'])\n"
                                '\n'
                                '    def test_multiple_signals(self):\n'
                                "        self.assertEqual(self.codes(missing=['A'], numbers=['99'], cite=False, "
                                "answer='B'), ['E004','E008','E006'])\n"
                                '\n'
                                '    def test_citation(self):\n'
                                "        self.assertEqual(self.codes(cite=False, answer='A [8]'), ['E007'])\n"
                                '\n'
                                '    def test_refusal(self):\n'
                                "        self.assertEqual(self.codes(terms='@brak', answer='A'), ['E010'])\n"
                                "        self.assertEqual(self.codes(terms='A', answer='Brak informacji', "
                                "present=True), ['E009'])\n"
                                '\n'
                                '    def test_technical(self):\n'
                                "        for error, code in [('PermissionDenied','E014'), ('ReadTimeout','E016'), "
                                "('Osiągnięty limit generowania','E011'), ('Brak wyniku OpenAI.','E017'), "
                                "('ConnectionError','E012')]:\n"
                                '            with self.subTest(error=error):\n'
                                '                self.assertEqual(self.codes(error=error), [code])\n'
                                '\n'
                                '    def test_other(self):\n'
                                '        self.assertEqual(self.codes(negation=True, bad_order=True, '
                                "expected_intent='FACT', intent='SUMMARY'), ['E015','E018','E013'])\n"
                                "        self.assertEqual(self.codes(), ['E005'])\n"
                                '\n'
                                '    def test_legacy_and_aggregate(self):\n'
                                '        '
                                "rows=[{'ok':False,'missing':['A']},{'ok':False,'missing':['B'],'cite':False},{'ok':True}]\n"
                                "        self.assertEqual([(x['code'],x['count']) for x in aggregate(rows)], "
                                "[('E004',2),('E008',1)])\n"),
 'knowledge/benchmark.py': ('06881060c28ec6f4bcbd1d3901ff296340f84ba82aa43bd0dab14f55d09af781',
                            '"""Lokalny generator prób oraz jawne metryki kontrolne RAG 4.19."""\n'
                            'import re\n'
                            'import statistics\n'
                            'import time\n'
                            'from itertools import zip_longest\n'
                            'from .ai_providers import ai_scope, local_test_scope, embedding_identifier, '
                            'llm_identifier, configuration_signature\n'
                            'from .department_acl import department_filter\n'
                            'from .models import Document, BenchmarkRun, EvaluationCase\n'
                            'from .rag import ask_with_diagnostics\n'
                            'from .routing_core import canonical_hash, contains_potential_secret\n'
                            'from .error_diagnostics import classify, aggregate\n'
                            '\n'
                            "WORD = re.compile(r'(?u)\\b\\w+(?:[-./]\\w+)*\\b')\n"
                            "CITE = re.compile(r'\\[(\\d{1,8})\\]')\n"
                            "STOP = set('jest oraz nie przez przed tylko podczas jeżeli należy przypadku który która "
                            'można które tego także między jeśli zgodnie jego być aby lub się dla jako przy '
                            "zostać'.split())\n"
                            '\n'
                            '\n'
                            'def snapshot(user):\n'
                            '    with ai_scope(user), local_test_scope():\n'
                            '        embed = embedding_identifier()\n'
                            '        config = dict(model=llm_identifier(), embedding=embed, '
                            'revision=configuration_signature())\n'
                            "    docs = Document.objects.filter(department_filter(user), status='ready', "
                            "embedding_model=embed).order_by('pk')\n"
                            "    versions = list(docs.values_list('pk', 'index_revision', 'department_id'))\n"
                            '    return docs, canonical_hash(versions), config\n'
                            '\n'
                            '\n'
                            'def gaps(doc):\n'
                            '    """Próby odtworzenia faktu z cytatu, bez kopiowania odpowiedzi do pytania."""\n'
                            '    seen = set()\n'
                            '    deferred = []\n'
                            "    for chunk in doc.chunks.order_by('position').values_list('text', flat=True):\n"
                            "        for line in re.split(r'\\n+|(?<=[.!?])\\s+', chunk):\n"
                            "            line = ' '.join(line.split()).strip('#* -')\n"
                            "            if len(line) < 30 or contains_potential_secret(line) or '@' in line:\n"
                            '                continue\n'
                            '            words = list(WORD.finditer(line))\n'
                            '            if len(words) < 5:\n'
                            '                continue\n'
                            '            def priority(m):\n'
                            '                w = m.group()\n'
                            '                return (any(c.isdigit() for c in w), w.isupper(), len(w))\n'
                            '            first = True\n'
                            '            for match in sorted(words, key=priority, reverse=True):\n'
                            '                value = match.group()\n'
                            '                if value.casefold() in STOP or (len(value) < 4 and not value.isupper() '
                            'and not any(c.isdigit() for c in value)):\n'
                            '                    continue\n'
                            '                left, right = line[:match.start()][-115:], line[match.end():][:115]\n'
                            "                if len(value)>55 or value.casefold() in (left+' '+right).casefold():\n"
                            '                    continue\n'
                            "                mask = left+'[…]' + right\n"
                            '                key = (mask.casefold(), value.casefold())\n'
                            '                if key in seen:\n'
                            '                    continue\n'
                            '                seen.add(key)\n'
                            "                item = dict(q=f'Jakiego wyrazu lub oznaczenia brakuje w cytacie „{mask}”? "
                            "Podaj dokładną treść luki i przypis [n].',\n"
                            "                           terms=value, doc=doc.pk, kind='luka')\n"
                            '                if first:\n'
                            '                    yield item\n'
                            '                    first = False\n'
                            '                elif len(deferred)<200:\n'
                            '                    deferred.append(item)\n'
                            '    yield from deferred\n'
                            '\n'
                            '\n'
                            'def unique(stream, limit):\n'
                            '    seen = set()\n'
                            '    for item in stream:\n'
                            "        if item and item['q'].casefold() not in seen:\n"
                            "            seen.add(item['q'].casefold())\n"
                            '            yield item\n'
                            '            if len(seen) >= limit:\n'
                            '                return\n'
                            '\n'
                            '\n'
                            'def generate(docs, limit):\n'
                            "    streams = [gaps(d) for d in docs.only('pk')]\n"
                            '    return list(unique((item for group in zip_longest(*streams) for item in group), '
                            'limit))\n'
                            '\n'
                            '\n'
                            'def manual(user, limit):\n'
                            '    return [dict(q=c.question, terms=c.expected_terms, doc=c.expected_document_id, '
                            "kind='ręczne')\n"
                            '            for c in EvaluationCase.objects.filter(owner=user, '
                            "enabled=True).order_by('pk')[:limit]]\n"
                            '\n'
                            '\n'
                            'def tokens(s):\n'
                            "    return {w.casefold() for w in WORD.findall(CITE.sub(' ', s))}\n"
                            '\n'
                            '\n'
                            'def score(case, answer, sources, context):\n'
                            "    expected = [v.strip().casefold() for v in case['terms'].split(';') if v.strip()]\n"
                            '    cited = {int(n) for n in CITE.findall(answer)}\n'
                            "    mapping = {s['number']:s['document_id'] for s in sources}\n"
                            '    ids = list(mapping.values())\n'
                            "    target = case['doc']\n"
                            '    hit = target in ids[:5] if target else None\n'
                            '    top = bool(ids and ids[0] == target) if target else None\n'
                            '    valid = bool(cited) and cited <= mapping.keys() and (\n'
                            '        not target or any(mapping[i] == target for i in cited))\n'
                            "    body = ' '.join(CITE.sub('', answer).casefold().split())\n"
                            "    matched = [bool(re.search(r'(?<!\\w)'+re.escape(x)+r'(?!\\w)',body)) for x in "
                            'expected]\n'
                            '    missing = [v for v, ok in zip(expected,matched) if not ok]\n'
                            '    # Kontrola liczb pomija numery przypisów. Jest to sygnał do przeglądu.\n'
                            '    numbers = {v for v in tokens(answer) if any(c.isdigit() for c in v)}\n'
                            '    suspicious = sorted(numbers - tokens(context))\n'
                            "    negation = any(re.search(r'\\bnie\\s+(?:\\w+\\s+){0,2}'+re.escape(v)+r'\\b',body) for "
                            'v in expected)\n'
                            "    cited_text = ' '.join(s.get('excerpt','') for s in sources if s['number'] in "
                            'cited).casefold()\n'
                            '    unsupported = [v for v in expected if v not in cited_text]\n'
                            "    bad_order = case.get('kind') == 'demo' and expected and expected[0] == 'rejestracja' "
                            'and not missing and (\n'
                            "        not body.index('rejestracja') < body.index('diagnoza') < "
                            "body.index('eskalacja'))\n"
                            "    if expected == ['@brak']:\n"
                            "        refused = bool(re.search(r'nie znalazłem odpowiedzi|brak "
                            '(?:informacji|danych|podstaw)|nie (?:ma|zawiera|znaleziono) '
                            "(?:informacji|danych|odpowiedzi)|nie wynika z',body))\n"
                            '        return dict(ok=refused and not suspicious, coverage=None, missing=[], hit=None, '
                            'top=None,\n'
                            '                    cite=None, numbers=suspicious, negation=False, '
                            'unsupported=[],bad_order=False)\n'
                            '    ok = not unsupported and not bad_order and bool(expected) and not missing and hit is '
                            'not False and valid and not suspicious and not negation\n'
                            '    return dict(ok=ok, coverage=round(100*sum(matched)/len(expected)) if expected else '
                            '0,\n'
                            '                unsupported=unsupported, bad_order=bad_order, missing=missing, hit=hit, '
                            'top=top, cite=valid, numbers=suspicious, negation=negation)\n'
                            '\n'
                            '\n'
                            'def execute(user, case, cloud=False):\n'
                            '    start = time.perf_counter()\n'
                            '    try:\n'
                            '        from .compact419 import collect\n'
                            '        with collect() as calls:\n'
                            "            answer, sources, diag = ask_with_diagnostics(user, case['q'], "
                            'evaluation=True,\n'
                            '                bypass_cache=True, detailed=True, cloud_consent=cloud)\n'
                            "        route = diag['routing']\n"
                            "        row = score(case, answer, sources, diag.get('llm_context',''))\n"
                            '        row.update(answer=answer, sources=[{k:s.get(k) for k in '
                            "('number','document_id','filename','page_number','chunk_id')} for s in sources],\n"
                            "                   model=route['actual_model'], provider=route['actual_provider'],\n"
                            "                   search=diag['search_ms'], generation=diag['generation_ms'],\n"
                            "                   warnings=diag.get('quality',{}).get('warnings',[]), error='')\n"
                            "        trace = diag.get('advanced_trace', {})\n"
                            "        if 'candidates' in trace:\n"
                            "            row['retrieval_candidates'] = [{k: c.get(k) for k in ('document_id', "
                            "'chunk_id')} for c in trace['candidates']]\n"
                            "        evidence = case.get('evidence')\n"
                            "        candidates = [s for s in sources if not case['doc'] or "
                            "s['document_id']==case['doc']]\n"
                            '        def norm(t):\n'
                            "            return ' '.join(t.casefold().split())\n"
                            "        values = [norm(t) for t in case['terms'].split(';') if t.strip()]\n"
                            "        found = (any(norm(evidence) in norm(s['excerpt']) for s in candidates) if "
                            'evidence else\n'
                            '                 '
                            "all(any(re.search(r'(?<!\\w)'+re.escape(v)+r'(?!\\w)',norm(s['excerpt'])) for s in "
                            'candidates)\n'
                            '                     for v in values))\n'
                            "        if values == ['@brak']:\n"
                            '            found = None\n'
                            "        row.update(context=diag.get('llm_context',''), intent=diag.get('intent',''),\n"
                            "                   present=found, calls=calls, before=diag.get('before_compact'),\n"
                            '                   count=len(sources),**(calls[-1] if calls else {}))\n'
                            '        if evidence and not found:\n'
                            "            row['ok']=False\n"
                            "        if calls and calls[-1].get('done_reason')=='length':\n"
                            "            row.update(ok=False,error='Osiągnięty limit generowania')\n"
                            "        if cloud and row['provider'] != 'openai':\n"
                            "            row.update(ok=False, error='Brak wyniku OpenAI. '+route.get('reason',''))\n"
                            "        if route.get('answer_incomplete'):\n"
                            "            row.update(ok=False, error='Odpowiedź niekompletna')\n"
                            '    except Exception as exc:\n'
                            "        row = dict(ok=False, error=type(exc).__name__, provider='error', model='')\n"
                            "    if row['error']:\n"
                            "        reason = 'Błąd wykonania'\n"
                            "    elif row['ok']:\n"
                            "        reason = 'Zaliczono'\n"
                            "    elif case['doc'] and not any(s['document_id']==case['doc'] for s in row['sources']):\n"
                            "        reason = 'Nie wybrano dokumentu'\n"
                            "    elif row['present'] is False:\n"
                            "        reason = 'Brak wzorca w kontekście'\n"
                            "    elif row['missing'] or row['numbers'] or row['negation'] or row.get('bad_order'):\n"
                            "        reason = 'Sprawdź treść odpowiedzi'\n"
                            "    elif row['cite'] is False or row['unsupported']:\n"
                            "        reason = 'Sprawdź przypisy'\n"
                            '    else:\n'
                            "        reason = 'Sprawdź odmowę'\n"
                            "    row['reason'] = reason\n"
                            "    row['elapsed'] = round((time.perf_counter()-start)*1000)\n"
                            '    result = dict(case, **row)\n'
                            "    result['diagnostics4192'] = classify(result)\n"
                            '    return result\n'
                            '\n'
                            '\n'
                            'def summary(run):\n'
                            '    rows = run.rows\n'
                            '    def avg(key, scale=1):\n'
                            '        values = [r[key] for r in rows if r.get(key) is not None]\n'
                            '        return round(statistics.mean(values)*scale,1) if values else None\n'
                            "    return dict(diagnostics=aggregate(rows), n=len(rows), passed=sum(r['ok'] for r in "
                            "rows), rate=avg('ok',100),\n"
                            "                errors=sum(bool(r['error']) for r in rows), coverage=avg('coverage'),\n"
                            "                present=avg('present',100), tps=avg('tps'), top=avg('top',100), "
                            "hit=avg('hit',100), cite=avg('cite',100),\n"
                            "                search=avg('search'), generation=avg('generation'), "
                            "elapsed=avg('elapsed'),\n"
                            "                models=', '.join(sorted({r['model'] for r in rows if r['model']})))\n"
                            '\n'
                            '\n'
                            'def previous(run):\n'
                            "    return BenchmarkRun.objects.filter(owner=run.owner, pk__lt=run.pk, state='done',\n"
                            "        suite=run.suite, corpus=run.corpus).order_by('-pk').first()\n"
                            '\n'
                            '\n'
                            'def compare(run, base):\n'
                            '    if not base or base.owner_id != run.owner_id or run.suite != base.suite or run.corpus '
                            '!= base.corpus:\n'
                            '        return None\n'
                            '    pairs = list(zip(run.rows, base.rows))\n'
                            "    return dict(base=base.pk, lost=[i for i,(r,b) in enumerate(pairs,1) if b['ok'] and "
                            "not r['ok']],\n"
                            "                gained=[i for i,(r,b) in enumerate(pairs,1) if r['ok'] and not b['ok']],\n"
                            "                delta=sum(int(r['ok'])-int(b['ok']) for r,b in pairs))\n"),
 'knowledge/lab419.py': ('8aad832a4db4bc9afce122d41d18302b37a0fa7b51e92eeeef9e0598f62cdc65',
                         'import csv\n'
                         'from io import BytesIO\n'
                         'from pathlib import Path\n'
                         'from django.http import HttpResponse, Http404\n'
                         'from django.shortcuts import get_object_or_404, redirect\n'
                         'from .benchmark import BenchmarkRun, compare, summary\n'
                         'from .error_diagnostics import diagnostics\n'
                         '\n'
                         '\n'
                         'def lab(request):\n'
                         "    runs = BenchmarkRun.objects.filter(owner=request.user).order_by('-pk')\n"
                         "    pk = request.GET.get('run')\n"
                         '    if pk and (not pk.isascii() or not pk.isdecimal() or len(pk)>16):\n'
                         '        raise Http404\n'
                         '    run = get_object_or_404(runs,pk=int(pk)) if pk else runs.first()\n'
                         '    from .labjobs import control, ACTIVE\n'
                         "    if request.POST.get('action') or request.GET.get('progress')=='1':\n"
                         '        return control(request,runs,run)\n'
                         "    context = {'web419': bool(run and run.state in ACTIVE), 'history419': "
                         "runs.defer('rows','cases')[:100]}\n"
                         '    if not run:\n'
                         '        return context\n'
                         "    base = runs.filter(pk=run.baseline,state='done').first()\n"
                         "    if request.method=='POST' and run.state in ('stopped','done'):\n"
                         "        index = request.POST.get('row','')\n"
                         "        verdict = request.POST.get('verdict')\n"
                         '        if not index.isascii() or not index.isdecimal() or len(index)>3 or '
                         "int(index)>=len(run.rows) or verdict not in ('tak','nie',''):\n"
                         '            raise Http404\n'
                         '        from django.db import transaction\n'
                         '        with transaction.atomic():\n'
                         '            locked = runs.select_for_update().get(pk=run.pk)\n'
                         "            locked.rows[int(index)]['human'] = verdict\n"
                         "            locked.save(update_fields=['rows'])\n"
                         "        return redirect(request.path+'?run='+str(run.pk)+'#case'+index)\n"
                         "    if request.GET.get('export')=='csv':\n"
                         '        return export_csv(run)\n'
                         "    if request.GET.get('export')=='pdf':\n"
                         '        return export_pdf(run)\n'
                         '    stats = summary(run)\n'
                         '    for row in run.rows:\n'
                         "        row['diagnostics4192'] = diagnostics(row)\n"
                         "    diff = compare(run,base) if run.state=='done' else None\n"
                         "    approved = sum(r.get('human')=='tak' for r in run.rows)\n"
                         "    checked = sum(bool(r.get('human')) for r in run.rows)\n"
                         "    keys = [('rate','Zaliczone'),('present','Wzorzec w kontekście'),('coverage','Pokrycie "
                         "fraz'),('top','Dokument na 1. miejscu'),\n"
                         "            ('hit','Dokument w top 5'),('cite','Numery przypisów')]\n"
                         '    old = summary(base) if diff else {}\n'
                         '    return dict(context,run419=run,stats419=stats,diff419=diff,old419=old,\n'
                         '                approved419=approved,checked419=checked,\n'
                         '                bars419=[(label,stats[key],old.get(key)) for key,label in keys])\n'
                         '\n'
                         '\n'
                         'def export_csv(run):\n'
                         "    result = HttpResponse(content_type='text/csv; charset=utf-8')\n"
                         '    result[\'Content-Disposition\'] = f\'attachment; filename="rag419-{run.pk}.csv"\'\n'
                         "    result.write('\\ufeff')\n"
                         "    w = csv.writer(result,delimiter=';')\n"
                         "    fields = 'kind q terms doc evidence ref_chunk ref_file ref_page intent reason present "
                         'count before prompt_tokens output_tokens tps prompt_ms answer provider model ok hit top cite '
                         'coverage missing unsupported bad_order numbers negation search generation elapsed error '
                         "human sources warnings'.split()\n"
                         "    w.writerow(['seria','wersja']+fields+['diagnostic_codes','diagnostic_details'])\n"
                         '    def safe(value):\n'
                         "        s = '' if value is None else str(value)\n"
                         '        return "\'"+s if s.lstrip().startswith((\'=\',\'+\',\'-\',\'@\')) else s\n'
                         '    for r in run.rows:\n'
                         "        w.writerow([run.pk,safe(run.label)]+[safe(r.get(k)) for k in fields]+[safe(', "
                         "'.join(d['code'] for d in diagnostics(r))), safe(' | '.join(d['code']+' '+d['label'] for d "
                         'in diagnostics(r)))])\n'
                         '    return result\n'
                         '\n'
                         '\n'
                         'def export_pdf(run):\n'
                         '    try:\n'
                         '        import reportlab\n'
                         '        from reportlab.pdfgen.canvas import Canvas\n'
                         '        from reportlab.pdfbase import pdfmetrics\n'
                         '        from reportlab.pdfbase.ttfonts import TTFont\n'
                         '        from reportlab.lib.utils import simpleSplit\n'
                         '    except ImportError:\n'
                         "        return HttpResponse('Zainstaluj reportlab według instrukcji wersji "
                         "4.19.',status=503)\n"
                         "    font = next((p for p in (Path('C:/Windows/Fonts/arial.ttf'),\n"
                         "        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),\n"
                         "        Path(reportlab.__file__).parent/'fonts/Vera.ttf') if p.exists()),None)\n"
                         '    if not font:\n'
                         "        return HttpResponse('Brak czcionki TrueType.',status=503)\n"
                         "    pdfmetrics.registerFont(TTFont('Rag419',str(font)))\n"
                         '    buf = BytesIO()\n'
                         '    c = Canvas(buf,pagesize=(595,842))\n'
                         "    c.setTitle(f'Raport RAG #{run.pk}')\n"
                         '    def page():\n'
                         '        c.setFillColorRGB(.08,.16,.29)\n'
                         '        c.rect(0,770,595,72,fill=1,stroke=0)\n'
                         '        c.setFillColorRGB(1,1,1)\n'
                         "        c.setFont('Rag419',14)\n"
                         "        c.drawString(35,796,f'RAG 4.19.2   /   Seria #{run.pk}   /   "
                         "{run.started:%Y-%m-%d}')\n"
                         "        c.setFont('Rag419',9)\n"
                         '        c.drawRightString(560,796,str(c.getPageNumber()))\n'
                         '        return 746\n'
                         '    y = page()\n'
                         '    def line(value,accent=False):\n'
                         '        nonlocal y\n'
                         '        size = 10 if accent else 9\n'
                         '        import re\n'
                         "        value = re.sub(r'(\\S{42})(?=\\S)',r'\\1 ',str(value))\n"
                         "        for text in simpleSplit(value,'Rag419',size,520):\n"
                         '            if y<40:\n'
                         '                c.showPage()\n'
                         '                y=page()\n'
                         '            c.setFillColorRGB(*((.05,.36,.43) if accent else (.10,.17,.28)))\n'
                         "            c.setFont('Rag419',size)\n"
                         '            c.drawString(36,y,text)\n'
                         '            y-=14\n'
                         '    s=summary(run)\n'
                         '    line(f"{run.label} / {run.state} / {run.config[\'mode\']} / {s[\'models\']}",True)\n'
                         '    line(f"Próby {s[\'n\']} z {len(run.cases)}   |   Zaliczone {s[\'passed\']}   |   Błędy '
                         '{s[\'errors\']}")\n'
                         '    line(f"Pokrycie fraz {s[\'coverage\']}%   |   Przypisy {s[\'cite\']}%   |   Średni czas '
                         '{s[\'elapsed\']} ms")\n'
                         "    line('Automatyczne sygnały wymagają weryfikacji merytorycznej.')\n"
                         "    for d in s['diagnostics']:\n"
                         '        line(f"{d[\'code\']} | {d[\'label\']} | {d[\'count\']} | {d[\'recommendation\']}")\n'
                         '    for i,r in enumerate(run.rows,1):\n'
                         '        if y<120:\n'
                         '            c.showPage()\n'
                         '            y=page()\n'
                         '        y-=10\n'
                         '        line(f"{i}. {r[\'q\']}", True)\n'
                         "        line('Wzorzec: '+r['terms']+'   |   Ocena człowieka: '+(r.get('human') or 'brak'))\n"
                         '        line(f"Test: {\'OK\' if r[\'ok\'] else \'do oceny\'}   |   {r[\'elapsed\']} ms   |   '
                         '{r[\'model\']}")\n'
                         "        if r.get('reason'):\n"
                         '            line(f"{r[\'reason\']} | Fragmenty {r.get(\'count\',\'—\')} | Tokeny wej./wyj. '
                         "{r.get('prompt_tokens','—')} / {r.get('output_tokens','—')} | tok/s "
                         '{r.get(\'tps\',\'—\')}")\n'
                         '        for d in diagnostics(r):\n'
                         '            line(f"{d[\'code\']} | {d[\'stage\']} | {d[\'label\']} | {d[\'certainty\']}")\n'
                         "        if r.get('evidence'):\n"
                         "            line('Cytat wzorcowy: '+r['evidence'])\n"
                         "        line(r['error'] or r.get('answer',''))\n"
                         "        for src in r.get('sources',[]):\n"
                         '            line(f"[{src[\'number\']}] {src[\'filename\']}   str. {src[\'page_number\'] or '
                         '\'—\'}")\n'
                         '    c.save()\n'
                         "    result=HttpResponse(buf.getvalue(),content_type='application/pdf')\n"
                         '    result[\'Content-Disposition\']=f\'attachment; filename="rag419-{run.pk}.pdf"\'\n'
                         '    return result\n'),
 'knowledge/labjobs.py': ('3df57f145d5a6aec46b52d197ec9f9b29de7fb79905f913d842e7268e63dda3b',
                          '"""Seria lokalna w osobnym procesie. Bez zgód chmurowych w żądaniach HTTP."""\n'
                          'import os\n'
                          'import subprocess\n'
                          'import sys\n'
                          'import time\n'
                          'from django.conf import settings\n'
                          'from django.contrib import messages\n'
                          'from django.contrib.auth import get_user_model\n'
                          'from django.db import transaction\n'
                          'from django.db.models import F\n'
                          'from django.http import Http404, JsonResponse\n'
                          'from django.shortcuts import redirect\n'
                          'from site_controls.models import SiteDisplay\n'
                          'from .benchmark import BenchmarkRun, canonical_hash, snapshot, previous, generate, manual, '
                          'execute\n'
                          'from .natural419 import natural\n'
                          '\n'
                          "ACTIVE = ('queued','web','stopping')\n"
                          'STALE = 1200\n'
                          '\n'
                          '\n'
                          'def start(request, runs, base=None):\n'
                          "    kind = request.POST.get('kind','natural')\n"
                          "    limit = request.POST.get('limit','20')\n"
                          "    builders = {'natural': natural, 'gaps':generate, 'manual':manual}\n"
                          "    if kind not in builders or limit not in ('5','10','20','50','100','200'):\n"
                          '        raise Http404\n'
                          '    docs, corpus, cfg = snapshot(request.user)\n'
                          "    if base and (base.state!='done' or base.corpus!=corpus):\n"
                          "        messages.error(request,'Seria nieukończona lub zmienił się indeks.')\n"
                          '        return redirect(request.path)\n'
                          '    if not docs.exists():\n'
                          "        messages.error(request,'Brak gotowych dokumentów dla modelu embeddingów.')\n"
                          '        return redirect(request.path)\n'
                          "    cases = base.cases if base else builders[kind](request.user if kind=='manual' else "
                          'docs,int(limit))\n'
                          "    allowed = set(docs.values_list('pk',flat=True))\n"
                          "    if not cases or any(c['doc'] and c['doc'] not in allowed for c in cases):\n"
                          "        messages.error(request,'Brak odpowiednich wzorców lub źródeł. Sprawdź indeks albo "
                          "dodaj pytania ręczne.')\n"
                          '        return redirect(request.path)\n'
                          "    cfg.update(mode='Ollama',version='4.19.2',heartbeat=time.time())\n"
                          "    label = request.POST.get('label','').strip()[:80] or ('Powtórka #'+str(base.pk) if base "
                          "else '4.19.2 · '+cases[0]['kind'])\n"
                          '    with transaction.atomic():\n'
                          '        # Pierwszy zapis serializuje równoległe kliknięcia w SQLite i PostgreSQL.\n'
                          '        if not '
                          "SiteDisplay.objects.filter(pk=1,quality_lab=True).update(quality_lab=F('quality_lab')):\n"
                          '            raise Http404\n'
                          '        active=runs.filter(state__in=ACTIVE).first()\n'
                          "        if active and time.time()-active.config['heartbeat'] < STALE:\n"
                          "            messages.info(request,'Seria jest już uruchomiona.')\n"
                          "            return redirect(f'{request.path}?run={active.pk}')\n"
                          '        if active:\n'
                          "            runs.filter(pk=active.pk).update(state='stopped')\n"
                          '        '
                          "run=BenchmarkRun.objects.create(owner=request.user,config=cfg,state='queued',label=label,\n"
                          '            corpus=corpus,cases=cases,suite=canonical_hash(cases))\n'
                          '        base=base or previous(run)\n'
                          '        if base:\n'
                          '            run.baseline=base.pk\n'
                          "            run.save(update_fields=['baseline'])\n"
                          '    try:\n'
                          '        '
                          "subprocess.Popen([sys.executable,str(settings.BASE_DIR/'manage.py'),'rag419_worker',str(run.pk)],\n"
                          '            cwd=str(settings.BASE_DIR),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,\n'
                          '            stderr=subprocess.DEVNULL,close_fds=True,\n'
                          "            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else "
                          '0)\n'
                          '    except OSError:\n'
                          "        runs.filter(pk=run.pk,state='queued').update(state='stopped')\n"
                          "        messages.error(request,'Nie udało się uruchomić procesu. Sprawdź środowisko "
                          "Pythona.')\n"
                          "    return redirect(f'{request.path}?run={run.pk}')\n"
                          '\n'
                          '\n'
                          'def control(request,runs,run):\n'
                          "    action=request.POST.get('action')\n"
                          "    if action=='start':\n"
                          '        return start(request,runs)\n'
                          '    if not run:\n'
                          '        raise Http404\n'
                          "    if action=='repeat':\n"
                          '        return start(request,runs,run)\n'
                          "    if action=='stop':\n"
                          "        runs.filter(pk=run.pk,state='queued').update(state='stopped')\n"
                          "        runs.filter(pk=run.pk,state='web').update(state='stopping')\n"
                          "        return redirect(f'{request.path}?run={run.pk}')\n"
                          "    if request.GET.get('progress')=='1':\n"
                          '        n=len(run.rows)\n'
                          '        remaining=len(run.cases)-n\n'
                          "        seconds=round(remaining*sum(x['elapsed'] for x in run.rows)/n/1000) if n else None\n"
                          '        return JsonResponse(dict(n=n,total=len(run.cases),seconds=seconds,state=run.state,\n'
                          "            stale=time.time()-run.config.get('heartbeat',time.time())>STALE))\n"
                          '    raise Http404\n'
                          '\n'
                          '\n'
                          'def work(pk):\n'
                          '    qs=BenchmarkRun.objects.filter(pk=pk)\n'
                          "    if not qs.filter(state='queued',config__mode='Ollama').update(state='web'):\n"
                          '        return\n'
                          '    run=qs.get()\n'
                          "    final='stopped'\n"
                          '    try:\n'
                          '        for case in run.cases:\n'
                          "            if not qs.filter(state='web').exists():\n"
                          "                run.config['notice']='Zatrzymano na życzenie.'\n"
                          '                return\n'
                          '            '
                          'user=get_user_model().objects.filter(pk=run.owner_id,is_active=True,is_superuser=True,is_staff=True).first()\n'
                          '            if not user or not SiteDisplay.objects.filter(pk=1,quality_lab=True).exists():\n'
                          "                run.config['notice']='Brak uprawnień lub wyłączono panel.'\n"
                          '                return\n'
                          '            _,version,current=snapshot(user)\n'
                          '            if version!=run.corpus or any(run.config[k]!=v for k,v in current.items()):\n'
                          "                run.config['notice']='Zmiana konfiguracji lub indeksu.'\n"
                          '                return\n'
                          '            row=execute(user,case,cloud=False)\n'
                          '            run.rows.append(row)\n'
                          "            run.config['heartbeat']=time.time()\n"
                          '            if not '
                          "qs.filter(state__in=('web','stopping')).update(rows=run.rows,config=run.config):\n"
                          '                return\n'
                          "            if len(run.rows)>=3 and all(x['error'] for x in run.rows[-3:]):\n"
                          "                run.config['notice']='Trzy kolejne błędy. Sprawdź Ollamę.'\n"
                          '                return\n'
                          '        if snapshot(user)[1]==run.corpus:\n'
                          "            final='done'\n"
                          '    except Exception as exc:\n'
                          "        run.config['notice']='Przerwano serię. '+type(exc).__name__\n"
                          '        raise\n'
                          '    finally:\n'
                          "        qs.filter(state__in=('web','stopping')).update(state=final,config=run.config)\n"),
 'knowledge/management/commands/rag419.py': ('037c5e0b10f1eaf7c2a11292cb410f79aaf9b8c05d2658deb7dcec1a468b283d',
                                             'from django.contrib.auth import get_user_model\n'
                                             'from django.core.management.base import BaseCommand, CommandError\n'
                                             'from knowledge.benchmark import (BenchmarkRun, canonical_hash, snapshot, '
                                             'generate, manual,\n'
                                             '                                 summary, previous, compare, execute)\n'
                                             '\n'
                                             '\n'
                                             'class Command(BaseCommand):\n'
                                             "    help = 'Testy RAG 4.19.2. Domyślnie lokalnie, poza historią pytań.'\n"
                                             '\n'
                                             '    def add_arguments(self, parser):\n'
                                             "        parser.add_argument('--user', required=True)\n"
                                             "        parser.add_argument('--limit',type=int,default=None)\n"
                                             '        mode = parser.add_mutually_exclusive_group()\n'
                                             "        mode.add_argument('--gaps',action='store_true')\n"
                                             "        mode.add_argument('--manual',action='store_true')\n"
                                             "        mode.add_argument('--repeat',type=int)\n"
                                             "        mode.add_argument('--demo',action='store_true')\n"
                                             "        parser.add_argument('--label',default='4.19.2')\n"
                                             "        parser.add_argument('--preview',action='store_true')\n"
                                             "        parser.add_argument('--openai',action='store_true')\n"
                                             "        parser.add_argument('--fail-on-regression',action='store_true')\n"
                                             '\n'
                                             '    def handle(self,*args,**opt):\n'
                                             '        def account():\n'
                                             '            user = '
                                             "get_user_model().objects.filter(username=opt['user'],is_active=True,\n"
                                             '                                                    '
                                             'is_superuser=True,is_staff=True).first()\n'
                                             '            if not user:\n'
                                             "                raise CommandError('Wymagany aktywny "
                                             "superadministrator.')\n"
                                             '            return user\n'
                                             '        user = account()\n'
                                             "        limit = opt['limit'] if opt['limit'] is not None else (200 if "
                                             "opt['demo'] or opt['manual'] or opt['gaps'] else 20)\n"
                                             '        if not 1 <= limit <= 200:\n'
                                             "            raise CommandError('Limit 1–200.')\n"
                                             '        docs, corpus, config = snapshot(user)\n'
                                             '        if not docs.exists():\n'
                                             "            raise CommandError('Brak gotowych dokumentów dla bieżącego "
                                             "modelu embeddingów.')\n"
                                             '        base = None\n'
                                             "        if opt['repeat'] is not None:\n"
                                             '            base = '
                                             "BenchmarkRun.objects.filter(owner=user,pk=opt['repeat'],state='done').first()\n"
                                             '            if not base or base.corpus != corpus:\n'
                                             "                raise CommandError('Brak ukończonej serii lub zmienił "
                                             "się indeks. Utwórz nową serię.')\n"
                                             '            cases = base.cases\n'
                                             "        elif opt['manual']:\n"
                                             '            cases = manual(user,limit)\n'
                                             "        elif opt['demo']:\n"
                                             '            from knowledge.demo419 import demo\n'
                                             '            cases = demo(docs)[:limit]\n'
                                             "        elif opt['gaps']:\n"
                                             '            cases = generate(docs,limit)\n'
                                             '        else:\n'
                                             '            from knowledge.natural419 import natural\n'
                                             '            cases = natural(docs,limit)\n'
                                             '        if not cases:\n'
                                             "            raise CommandError('Brak przypadków. Dodaj pytania ręczne "
                                             "lub sprawdź dokumenty.')\n"
                                             "        allowed = set(docs.values_list('pk',flat=True))\n"
                                             "        if any(c['doc'] and c['doc'] not in allowed for c in cases):\n"
                                             "            raise CommandError('Oczekiwane źródło nie jest gotowe.')\n"
                                             '        self.stdout.write(f"Liczba pytań: {len(cases)}. Model lokalny: '
                                             '{config[\'model\']}")\n'
                                             "        if opt['preview']:\n"
                                             '            for i,c in enumerate(cases,1):\n'
                                             '                self.stdout.write(f"{i}. {c[\'q\']} → {c[\'terms\']} '
                                             '(dok. {c[\'doc\']})")\n'
                                             "                if c.get('evidence'):\n"
                                             "                    self.stdout.write('   '+c['evidence'])\n"
                                             '            return\n'
                                             "        if opt['fail_on_regression'] and not base:\n"
                                             "            raise CommandError('Wskaż serię odniesienia przez --repeat "
                                             "ID.')\n"
                                             "        config.update(version='4.19.2',mode='OpenAI' if opt['openai'] "
                                             "else 'Ollama')\n"
                                             '        run = '
                                             "BenchmarkRun.objects.create(owner=user,label=opt['label'][:80],cases=cases,\n"
                                             '            suite=canonical_hash(cases),corpus=corpus,config=config)\n'
                                             '        base = base or previous(run)\n'
                                             '        run.baseline = base.pk if base else None\n'
                                             "        self.stdout.write(f'Seria #{run.pk}')\n"
                                             '        try:\n'
                                             '            for i,c in enumerate(cases,1):\n'
                                             "                if opt['openai']:\n"
                                             "                    self.stdout.write(c['q'])\n"
                                             "                    if input('Płatne API. Zezwalasz na przesłanie tego "
                                             'pytania i dopuszczonych źródeł do OpenAI wraz z ewentualną korektą? '
                                             "Wpisz TAK: ') != 'TAK':\n"
                                             "                        raise CommandError('Brak zgody. Przerwano.')\n"
                                             '                user = account()\n'
                                             '                _, version, current = snapshot(user)\n'
                                             '                if version != corpus or any(config[k]!=v for k,v in '
                                             'current.items()):\n'
                                             "                    raise CommandError('Zmiana indeksu lub konfiguracji. "
                                             "Przerwano.')\n"
                                             "                row = execute(user,c,opt['openai'])\n"
                                             '                run.rows.append(row)\n'
                                             '                if i%5==0:\n'
                                             "                    run.save(update_fields=['rows','baseline'])\n"
                                             '                self.stdout.write(f"{i}/{len(cases)} {row[\'provider\']} '
                                             '{row[\'elapsed\']} ms " +\n'
                                             "                                  (row['error'] or ('OK' if row['ok'] "
                                             "else 'do oceny')) +\n"
                                             "                                  (' | ' + ', '.join(d['code'] for d in "
                                             "row['diagnostics4192']) if row['diagnostics4192'] else ''))\n"
                                             "                if i>=3 and all(r['error'] for r in run.rows[-3:]):\n"
                                             "                    raise CommandError('Trzy kolejne błędy. Sprawdź "
                                             "model, serwer i polityki.')\n"
                                             '            if snapshot(account())[1] != corpus:\n'
                                             "                raise CommandError('Indeks zmieniony podczas testu.')\n"
                                             "            run.state = 'done'\n"
                                             '        finally:\n'
                                             "            if run.state != 'done':\n"
                                             "                run.state = 'stopped'\n"
                                             "            run.save(update_fields=['rows','state','baseline'])\n"
                                             '        stats = summary(run)\n'
                                             '        self.stdout.write(f"Seria #{run.pk}, zaliczone '
                                             '{stats[\'passed\']}/{len(cases)}, błędy {stats[\'errors\']}.")\n'
                                             '        diff = compare(run,base)\n'
                                             '        if diff:\n'
                                             '            self.stdout.write(f"Porównanie z #{base.pk}. Regresje '
                                             '{diff[\'lost\']}, poprawy {diff[\'gained\']}")\n'
                                             "            if opt['fail_on_regression'] and (diff['lost'] or "
                                             "stats['errors']):\n"
                                             "                raise CommandError('Regresja lub błąd serii.')\n"),
 'knowledge/templates/knowledge/_lab419.html': ('04d41db4c50e760253c5bf55f703f3349d078cb2a3723d1165c4148aa812c455',
                                                '<style>\n'
                                                '.lab419{--ink:#163350;--teal:#08776e}.lab419 '
                                                '.strap{letter-spacing:.13em;font-weight:700;color:var(--teal);font-size:12px}.lab419 '
                                                'code{overflow-wrap:anywhere}.lab419 h2{margin:.5em 0}.lab419 '
                                                'meter{width:100%;height:20px;accent-color:var(--teal)}.lab419 '
                                                '.bar{display:grid;grid-template-columns: minmax(100px,1fr) 2fr '
                                                '72px;gap:12px;align-items:center;margin:.45em 0}.lab419 '
                                                'details{padding:10px 0;border-bottom:1px solid #aac3ce}.lab419 '
                                                'summary{cursor:pointer;line-height:1.55}.lab419 '
                                                '.bad{color:#ae3e24}.lab419 .ok{color:var(--teal)}.lab419 '
                                                'pre{white-space:pre-wrap;overflow-wrap:anywhere}.lab419 '
                                                '.actions{display:flex;flex-wrap:wrap;gap:12px;align-items:center}.lab419 '
                                                'button{cursor:pointer}.lab419 .metric{overflow-wrap:anywhere}\n'
                                                '</style>\n'
                                                '<section class="lab419">\n'
                                                '<div class="strap">RAG 4.19.2 / EWALUACJA</div>\n'
                                                '<h2>Serie kontrolne</h2>\n'
                                                '{% include "knowledge/_series4191.html" %}\n'
                                                '{% if run419 %}\n'
                                                '<form class="actions" method="get"><select aria-label="Historia '
                                                'serii" name="run">{% for r in history419 %}<option value="{{ r.pk }}" '
                                                '{% if r.pk == run419.pk %}selected{% endif %}>#{{ r.pk }} · {{ '
                                                'r.started|date:"d.m.Y H:i" }} · {{ r.label }} · {{ r.config.mode }} · '
                                                '{{ r.state }}</option>{% endfor %}</select><button>Pokaż '
                                                'serię</button>\n'
                                                '<a href="?run={{ run419.pk }}&amp;export=csv">Pobierz CSV</a><a '
                                                'href="?run={{ run419.pk }}&amp;export=pdf">Pobierz PDF</a></form>\n'
                                                '<h2>#{{ run419.pk }} · {{ run419.label }}</h2>\n'
                                                '<p>{{ stats419.models|default:"Brak wywołania modelu" }} · {{ '
                                                "run419.config.embedding }} · {% if run419.state == 'done' "
                                                "%}ukończono{% elif run419.state == 'stopped' %}przerwano{% else %}w "
                                                'toku lub bez sygnału zakończenia{% endif %}</p>\n'
                                                '<div class="metrics">\n'
                                                '<div class="metric"><b>{{ stats419.n }}/{{ run419.cases|length '
                                                '}}</b>Wykonane próby</div>\n'
                                                '<div class="metric"><b>{{ stats419.passed }}</b>Zaliczone '
                                                'automatycznie</div>\n'
                                                '<div class="metric"><b>{{ stats419.errors }}</b>Błędy</div>\n'
                                                '<div class="metric"><b>{{ approved419 }}/{{ checked419 }}</b>Poprawne '
                                                'według recenzenta / ocenione</div>\n'
                                                '</div>\n'
                                                '{% if diff419 %}<p>Porównanie z <a href="?run={{ diff419.base }}">#{{ '
                                                'diff419.base }}</a> · {{ old419.models }} · zmiana liczby zaliczeń {{ '
                                                'diff419.delta|stringformat:"+d" }}. Regresje {{ diff419.lost|length '
                                                '}}, poprawy {{ diff419.gained|length }}.</p>\n'
                                                '<p>Dolny pasek pokazuje poprzednią serię.</p>{% endif %}\n'
                                                '{% for label,value,old in bars419 %}{% if value != None %}\n'
                                                '<div class="bar"><span>{{ label }}</span><div><meter min="0" '
                                                'max="100" value="{{ value|stringformat:\'.1f\' }}"></meter>{% if old '
                                                '!= None %}<meter min="0" max="100" value="{{ old|stringformat:\'.1f\' '
                                                '}}" title="{{ old }}%"></meter>{% endif %}</div><strong>{{ value '
                                                '}}%</strong></div>{% endif %}{% endfor %}\n'
                                                '<p>Średnia szybkość ostatniego wywołania na próbę {{ '
                                                'stats419.tps|default_if_none:"—" }} tok/s. Średnio w ms · '
                                                'wyszukiwanie {{ stats419.search|default_if_none:"—" }} · generowanie '
                                                '{{ stats419.generation|default_if_none:"—" }} · całość {{ '
                                                'stats419.elapsed|default_if_none:"—" }}.</p>\n'
                                                '<small>Błędy obniżają wynik serii. Metryki szczegółowe uwzględniają '
                                                'tylko dostępne pomiary. Numery przypisów i dopasowanie fraz nie '
                                                'potwierdzają prawdziwości odpowiedzi. Porównaj ją z '
                                                'dokumentem.</small>\n'
                                                '{% if run419.state == \'done\' %}<form method="post" action="?run={{ '
                                                'run419.pk }}">{% csrf_token %}<button name="action" '
                                                'value="repeat">Powtórz serię lokalnie i '
                                                'porównaj</button></form><p>Test regresji w terminalu</p><code>python '
                                                'manage.py rag419 --user "{{ request.user.username }}" --repeat {{ '
                                                'run419.pk }} --fail-on-regression</code>{% endif %}\n'
                                                '<h3>Diagnostyka błędów (4.19.2)</h3>\n'
                                                '<p>Jedna próba może mieć kilka kodów. Sygnały nie są dowodem '
                                                'halucynacji ani wycieku danych.</p>\n'
                                                '{% for d in stats419.diagnostics %}<p><b>{{ d.code }} · {{ d.label }} '
                                                '— {{ d.count }}</b><br>{{ d.stage }} · {{ d.recommendation }}</p>{% '
                                                'empty %}<p>Brak zarejestrowanych sygnałów.</p>{% endfor %}\n'
                                                '<h3>Odpowiedzi i weryfikacja</h3>\n'
                                                '{% for r in run419.rows %}\n'
                                                '<details id="case{{ forloop.counter0 }}"><summary><strong class="{% '
                                                'if r.ok %}ok{% else %}bad{% endif %}">{{ forloop.counter }} · {% if '
                                                'forloop.counter in diff419.lost %}REGRESJA{% elif r.error %}BŁĄD{% '
                                                'elif r.ok %}OK{% else %}SPRAWDŹ{% endif %}</strong> · {{ r.q }} {% if '
                                                'r.human %} · Ocena {{ r.human }}{% endif %}</summary>\n'
                                                '<p>Wzorzec <b>{{ r.terms }}</b> · dokument #{{ r.doc|default:"—" }} · '
                                                '{{ r.provider }} · {{ r.elapsed }} ms</p>\n'
                                                '{% include "knowledge/_case4191.html" %}\n'
                                                '{% for d in r.diagnostics4192 %}<p><b>{{ d.code }} · {{ d.stage '
                                                '}}</b> — {{ d.label }} ({{ d.certainty }}). {{ d.recommendation '
                                                '}}</p>{% endfor %}\n'
                                                '<pre>{% firstof r.error r.answer %}</pre>\n'
                                                '{% for s in r.sources %}<a href="{% url \'preview_document\' '
                                                's.document_id %}">[{{ s.number }}] {{ s.filename }}</a> {{ '
                                                's.page_number|default:"" }} {% endfor %}\n'
                                                '<p>Brakujące frazy — {{ r.missing|join:", "|default:"brak" }}. Frazy '
                                                'poza cytowanymi fragmentami — {{ r.unsupported|join:", '
                                                '"|default:"brak" }}. {% if r.bad_order %}Sprawdź kolejność kroków.{% '
                                                'endif %} Liczby i kody spoza kontekstu — {{ r.numbers|join:", '
                                                '"|default:"brak" }}. Przypisy — {{ r.cite|yesno:"OK,sprawdź,—" }}. {% '
                                                'if r.negation %}Możliwe zaprzeczenie.{% endif %} {{ r.warnings|join:" '
                                                '" }}</p>\n'
                                                "{% if not web419 and run419.state != 'running' and not r.error "
                                                '%}<form method="post" action="?run={{ run419.pk }}">{% csrf_token '
                                                '%}<input type="hidden" name="row" value="{{ forloop.counter0 }}">Czy '
                                                'odpowiedź jest poprawna merytorycznie? <button name="verdict" '
                                                'value="tak">Tak</button> <button name="verdict" '
                                                'value="nie">Nie</button> <button name="verdict" value="">Cofnij '
                                                'ocenę</button></form>{% endif %}\n'
                                                '</details>{% endfor %}\n'
                                                '{% endif %}\n'
                                                '</section>\n')}


def digest(b):
    return hashlib.sha256(b.replace(b'\r\n', b'\n')).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', default='.')
    p.add_argument('--check', action='store_true', help='Only verify compatibility')
    p.add_argument('--test', action='store_true', help='Run Django test suite after upgrade; restore files on failure')
    args = p.parse_args()
    root = Path(args.root).resolve()
    if not (root/'manage.py').is_file():
        p.error('Nie znaleziono manage.py w katalogu projektu.')
    changes = []
    for name, (old, content) in PAYLOAD.items():
        path = root/name
        if path.resolve() != path or not path.parent.is_dir():
            p.error('Nieprawidlowa sciezka: '+name)
        current = digest(path.read_bytes()) if path.exists() else None
        new = digest(content.encode('utf-8'))
        if current == new:
            continue
        if current != old:
            p.error('Niezgodny plik bazowy: '+name+'; nic nie zmieniono.')
        changes.append(name)
    print('Zgodnosc OK. Pliki do aktualizacji:', len(changes))
    if args.check:
        return
    if not changes:
        print('Wersja 4.19.2 juz zainstalowana.')
        return
    backup = root/'_kqg_backups'/('4_19_2_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    backup.mkdir(parents=True)
    saved = {}
    for name in changes:
        path = root/name
        saved[name] = path.exists()
        if path.exists():
            target = backup/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path,target)
    touched = []
    try:
        for name in changes:
            path = root/name
            touched.append(name)
            path.write_bytes(PAYLOAD[name][1].encode('utf-8'))
        subprocess.run([sys.executable,'-m','unittest','knowledge.tests_lab4192'],cwd=root,check=True)
        if args.test:
            subprocess.run([sys.executable,'manage.py','test'],cwd=root,check=True)
    except BaseException:
        for name in reversed(touched):
            path = root/name
            if saved[name]:
                shutil.copy2(backup/name,path)
            else:
                path.unlink(missing_ok=True)
        print('Przywrocono poprzednie pliki.',file=sys.stderr)
        raise
    print('RAG 4.19.2 OK. Backup:',backup)
    print('Brak migracji i nowych zaleznosci. Baza danych nie jest modyfikowana przez instalator.')

if __name__ == '__main__':
    main()

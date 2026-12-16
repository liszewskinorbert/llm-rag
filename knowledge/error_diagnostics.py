"""Derive explainable signals from benchmark observations, including legacy rows."""
import re
from collections import Counter
from .error_taxonomy import TAXONOMY

REFUSAL = re.compile(r'nie znalazłem odpowiedzi|brak (?:informacji|danych|podstaw|zaindeksowanych dokumentów)|nie (?:ma|zawiera|znaleziono) (?:informacji|danych|odpowiedzi)|nie wynika z', re.I)


def classify(row):
    codes = []
    def add(code):
        if code not in codes:
            codes.append(code)
    error = str(row.get('error') or '')
    answer = row.get('answer') or ''
    negative = str(row.get('terms','')).strip().casefold() == '@brak'
    target = row.get('doc')
    ref = row.get('ref_chunk')
    sources = row.get('sources')
    candidates = row.get('retrieval_candidates')
    selected_ids = {s.get('chunk_id') for s in sources or []}
    selected_docs = {s.get('document_id') for s in sources or []}
    if error:
        lower = error.casefold()
        if 'permission' in lower:
            add('E014')
        elif 'timeout' in lower or 'timed out' in lower:
            add('E016')
        elif 'limit generowania' in lower or row.get('done_reason') == 'length':
            add('E011')
        elif 'brak wyniku openai' in lower or 'configuration' in lower or 'improperlyconfigured' in lower:
            add('E017')
        elif 'niekompletna' in lower:
            add('E004')
        else:
            add('E012')
    if row.get('done_reason') == 'length':
        add('E011')
    if not row.get('ok') and (not error or sources is not None):
        if not negative and sources is not None:
            if target and target not in selected_docs:
                if candidates is not None and not any(c.get('document_id') == target for c in candidates):
                    add('E001')
                else:
                    add('E003')
            elif ref and row.get('present') is False and ref not in selected_ids and candidates is not None:
                add('E003' if any(c.get('chunk_id') == ref for c in candidates) else 'E002')
            if row.get('present') is False and not any(c in codes for c in ('E001','E002','E003')):
                add('E003')
        if negative:
            if not REFUSAL.search(answer):
                add('E010')
        else:
            if row.get('missing'):
                add('E004')
            if row.get('cite') is False:
                add('E007' if re.search(r'\[\d+\]',answer) else 'E008')
            if row.get('unsupported'):
                add('E007')
            if REFUSAL.search(answer) and row.get('present') is True:
                add('E009')
        if row.get('numbers'):
            add('E006')
        if row.get('negation'):
            add('E015')
        if row.get('bad_order'):
            add('E018')
        if row.get('expected_intent') and row.get('intent') and row['expected_intent'] != row['intent']:
            add('E013')
        if not codes:
            add('E005')
    return [dict(code=c, stage=TAXONOMY[c][0], label=TAXONOMY[c][1], recommendation=TAXONOMY[c][2],
                 certainty='techniczny' if c in ('E011','E012','E014','E016','E017') else 'sygnał') for c in codes]


def diagnostics(row):
    return row.get('diagnostics4192', classify(row))


def aggregate(rows):
    counts = Counter(d['code'] for row in rows for d in diagnostics(row))
    return [dict(code=c, count=n, stage=TAXONOMY[c][0], label=TAXONOMY[c][1], recommendation=TAXONOMY[c][2])
            for c,n in sorted(counts.items(), key=lambda item:(-item[1], item[0]))]

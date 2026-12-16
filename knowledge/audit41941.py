"""Porównanie pierwszej odpowiedzi z wynikiem po korektach, tylko dla ewaluacji."""
import json


def inspect_first(case, row, diag, sources, raw):
    from .benchmark import score
    route = diag.get('routing', {})
    row['quality_ms'] = diag.get('quality_ms')
    row['fallback'] = row.get('grounding_mode') == 'quote'
    if row.get('ground_reason'):
        row['decision'] = row['ground_reason']
    elif diag.get('citation_retry'):
        row['decision'] = 'Sam przypis. ' + ('Użyto ponowienia.' if diag.get('citation_retry_used') else 'Ponowienie nieskuteczne.')
    elif diag.get('advanced_retry_attempted'):
        row['decision'] = 'Brak kroków procedury. ' + ('Użyto ponowienia.' if diag.get('advanced_retry_used') else 'Zachowano pierwszą odpowiedź.')
    elif route.get('retry_attempted'):
        row['decision'] = 'Kontrola odpowiedzi API. ' + ('Użyto ponowienia.' if route.get('retry_used') else 'Zachowano pierwszą odpowiedź.')
    if raw is None:
        row['raw_status'] = 'Bez wywołania LLM' if not diag.get('grounded', {}).get('called', True) else 'Brak zapisu odpowiedzi LLM'
        return
    # Only public message content, never reasoning, prompts or provider credentials.
    raw = raw.replace(chr(0), '�').encode('utf-8','replace').decode()
    text, valid = raw, True
    if 'grounded' in diag:
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            obj = None
        valid = isinstance(obj, dict) and isinstance(obj.get('answer'), str) and type(obj.get('source')) is int
        if valid:
            src = obj['source']
            text = obj['answer'].replace(chr(0), '�').encode('utf-8','replace').decode()
            if src:
                text += f' [{src}]'
            valid = src in diag.get('sent_sources', {}) or (src == 0 and not obj['answer'].strip())
    initial = score(case, text, sources, row['context'])
    complete = not (row.get('calls') and row['calls'][0].get('done_reason') == 'length') and not diag.get('first_incomplete')
    ok = bool(valid and complete and initial['ok'] and (not case.get('evidence') or row['present']))
    row.update(raw_output=raw, first_answer=text, first_ok=ok, first_coverage=initial['coverage'],
               first_cite=initial['cite'], raw_status='Ucięta odpowiedź' if not complete else
               'Nieprawidłowy format lub źródło' if not valid else 'Pierwsze wywołanie',
               transition=('zaliczona' if ok else 'do sprawdzenia') + ' → ' +
               ('błąd' if row['error'] else 'zaliczona' if row['ok'] else 'do sprawdzenia'))


def metrics(rows):
    paired = [r for r in rows if isinstance(r.get('first_ok'), bool)]
    n = len(paired)
    fallback = sum(r.get('grounding_mode') == 'quote' for r in rows)
    def rate(count, total):
        return f'{count}/{total} · {100*count/total:.1f}%' if total else 'brak danych'
    return dict(n=n, total=len(rows), first=rate(sum(r['first_ok'] for r in paired), n),
                final=rate(sum(bool(r['ok']) for r in paired), n),
                fallback=rate(fallback, len(rows)), excluded=len(rows)-n,
                gained=sum(not r['first_ok'] and bool(r['ok']) for r in paired),
                lost=sum(r['first_ok'] and not r['ok'] for r in paired))


def summary_line(rows):
    m = metrics(rows)
    return (f"LLM {m['first']} | RAG w tych samych próbach {m['final']} | "
            f"poprawy {m['gained']} | pogorszenia {m['lost']} | cytaty zastępcze {m['fallback']}")

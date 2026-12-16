"""Retrieval-only evaluation. One annotated document and optionally one chunk per query."""
from statistics import mean
from .retrieval_metrics import extra_fields
from time import perf_counter

MODE = 'Retrieval'
LEVELS = ('doc', 'chunk')
CUTOFFS = (1, 5, 10)
FIELDS = ('rank', 'r1', 'r5', 'r10', 'p1', 'p5', 'p10', 'rr', 'context')
COLUMNS = [f'{level}_{field}' for level in LEVELS for field in FIELDS]


def eligible(case):
    return bool(case.get('doc')) and case.get('terms', '').strip().casefold() != '@brak'


def measure(case, candidates, context):
    """Deduplicate by first occurrence, with fixed K precision even for short lists."""
    result = {}
    for level, reference in [('doc', case['doc']), ('chunk', case.get('ref_chunk'))]:
        key = 'chunk_id' if level == 'chunk' else 'document_id'
        ids = list(dict.fromkeys(item[key] for item in candidates))
        result[level + '_ids'] = ids[:10]
        if not reference:
            continue
        rank = ids.index(reference) + 1 if reference in ids else None
        values = dict(rank=rank, rr=1 / rank if rank else 0,
                      context=int(any(item[key] == reference for item in context)))
        for k in CUTOFFS:
            hit = int(rank is not None and rank <= k)
            values[f'r{k}'] = hit
            values[f'p{k}'] = hit / k
        result.update({f'{level}_{field}': value for field, value in values.items()})
    return result


def execute_search(user, case):
    from .rag import retrieve_only
    start = perf_counter()
    row = dict(case, provider=MODE, model='', error='', ok=False)
    try:
        candidates, selected = retrieve_only(user, case['q'])
        row.update(measure(case, candidates, selected))
        row['context_ids'] = [item['chunk_id'] for item in selected]
        row['ok'] = bool(row.get('chunk_context', row['doc_context']))
    except Exception as exc:
        row['error'] = type(exc).__name__
    row['elapsed'] = round((perf_counter() - start) * 1000, 2)
    return row


def report(rows):
    valid = [row for row in rows if not row['error']]
    result = []
    for level, title in [('doc', 'Dokumenty'), ('chunk', 'Fragmenty')]:
        group = [r for r in valid if level + '_rr' in r]
        if group:
            data = {field: round(mean(row[level + '_' + field] for row in group), 5)
                    for field in FIELDS if field != 'rank'}
            extras = [extra_fields(r) for r in group]
            for k in (5, 10):
                for name, field in [('map','ap'), ('ndcg','ndcg')]:
                    key = level+'_'+field+str(k)
                    data[name+str(k)] = (round(mean(x[key] for x in extras), 5)
                                         if all(key in x for x in extras) else None)
            result.append(dict(title=title, n=len(group), **data))
    return result


def lines(rows):
    for item in report(rows):
        yield (f"{item['title']} (n={item['n']}) | Recall@1/5/10 "
               f"{item['r1']}/{item['r5']}/{item['r10']} | Precision@1/5/10 "
               f"{item['p1']}/{item['p5']}/{item['p10']} | MRR {item['rr']} | "
               f"Context Recall {item['context']}")

        if item['map10'] is not None:
            yield (f"{item['title']} | MAP@5/10 {item['map5']}/{item['map10']} | "
                   f"nDCG@5/10 {item['ndcg5']}/{item['ndcg10']}")

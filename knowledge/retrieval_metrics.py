"""Binary relevance, one annotated source per question and level, stored top ten."""
from math import log2
from statistics import mean

LEVELS = (('doc', 'doc', 'Dokumenty'), ('chunk', 'ref_chunk', 'Fragmenty'))
METRICS = ('recall', 'precision', 'mrr', 'map', 'ndcg')
EXTRA = [level+'_'+name+str(k) for level, _, _ in LEVELS
         for name in ('ap', 'ndcg') for k in (5, 10)]


def rankings(rows, level):
    ref = dict((key, field) for key, field, _ in LEVELS)[level]
    qrels, run = {}, {}
    for i, row in enumerate(rows, 1):
        ids = row.get(level+'_ids')
        if row.get('error') or not row.get(ref) or not isinstance(ids, list):
            continue
        key = f'q{i}'
        qrels[key] = {str(row[ref]): 1}
        unique = list(dict.fromkeys(str(x) for x in ids if x is not None))[:10]
        run[key] = {item: float(10-j) for j, item in enumerate(unique)}
    return qrels, run


def score(target, ranking):
    rank = next((i for i, item in enumerate(ranking, 1) if item in target), None)
    values = {}
    for k in (1, 5, 10):
        hit = int(rank is not None and rank <= k)
        rr = 1/rank if hit else 0.
        for metric, value in zip(METRICS, (hit, hit/k, rr, rr, 1/log2(rank+1) if hit else 0.)):
            values[f'{metric}@{k}'] = value
    return values


def extra_fields(row):
    fields = {}
    for level, _, _ in LEVELS:
        q, r = rankings([row], level)
        if q:
            values = score(q['q1'], r['q1'])
            for k in (5, 10):
                fields[level+'_ap'+str(k)] = values[f'map@{k}']
                fields[level+'_ndcg'+str(k)] = values[f'ndcg@{k}']
    return fields


def average(qrels, run):
    scores = [score(target, run[q]) for q, target in qrels.items()]
    return {m: mean(s[m] for s in scores) for m in scores[0]} if scores else {}


def comparison(rows, previous):
    if len(rows) != len(previous):
        return []
    result = []
    for level, _, title in LEVELS:
        q, r = rankings(rows, level)
        b, old = rankings(previous, level)
        paired = {key: v for key, v in q.items() if b.get(key) == v and
                  rows[int(key[1:])-1].get('q') == previous[int(key[1:])-1].get('q')}
        if paired:
            current, baseline = average(paired, r), average(paired, old)
            result.append(dict(title=title, n=len(paired), changes=[
                (name, round(baseline[name], 5), round(current[name], 5),
                 round(current[name]-baseline[name], 5))
                for name in ('map@5','map@10','ndcg@5','ndcg@10')]))
    return result

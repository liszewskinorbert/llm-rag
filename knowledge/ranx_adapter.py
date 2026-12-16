"""Optional independent check, run only in the management command."""
from math import isclose
from .retrieval_metrics import LEVELS, average, rankings


def verify(rows):
    from ranx import Qrels, Run, evaluate
    results = []
    for level, _, title in LEVELS:
        qrels, run = rankings(rows, level)
        if not qrels:
            continue
        expected = average(qrels, run)
        # Some ranx versions cannot ingest empty lists. These queries contribute
        # zero to all metrics, so restore their weight after evaluation.
        nonempty = {key: items for key, items in run.items() if items}
        measured = dict.fromkeys(expected, 0.)
        if nonempty:
            actual = evaluate(Qrels({key: qrels[key] for key in nonempty}),
                              Run(nonempty), list(expected))
            measured = {m: float(actual[m])*len(nonempty)/len(qrels) for m in expected}
        wrong = [m for m in expected if not isclose(expected[m], measured[m], abs_tol=1e-6)]
        if wrong:
            raise ValueError(title+' · rozbieżne metryki '+', '.join(wrong))
        results.append((title, len(qrels), len(nonempty), measured))
    return results

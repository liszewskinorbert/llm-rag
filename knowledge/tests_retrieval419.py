from unittest import TestCase
from .retrieval419 import eligible, measure, report


def source(doc, chunk):
    return dict(document_id=doc, chunk_id=chunk)


class Metrics(TestCase):
    def test_document_dedup_and_compaction(self):
        candidates = [source(2, 1), source(2, 2), source(3, 3), source(3, 4)]
        row = measure(dict(doc=3, ref_chunk=4), candidates, candidates[:3])
        self.assertEqual(row['doc_rank'], 2)
        self.assertEqual(row['chunk_rank'], 4)
        self.assertEqual(row['doc_rr'], .5)
        self.assertEqual(row['chunk_rr'], .25)
        self.assertEqual(row['doc_context'], 1)
        self.assertEqual(row['chunk_context'], 0)
        self.assertEqual(row['doc_p5'], .2)
        self.assertEqual(row['chunk_r1'], 0)

    def test_cutoffs_and_mrr(self):
        candidates = [source(i, i) for i in range(1, 13)]
        for rank in [1, 2, 5, 6, 10, 11]:
            row = measure(dict(doc=rank), candidates, [])
            self.assertEqual(row['doc_rr'], 1/rank)
            for k in (1, 5, 10):
                self.assertEqual(row[f'doc_r{k}'], int(rank <= k))
                self.assertEqual(row[f'doc_p{k}'], int(rank <= k)/k)

    def test_missing_labels_and_errors(self):
        rows = [dict(error='', **measure(dict(doc=5), [], [])),
                dict(error='', **measure(dict(doc=1, ref_chunk=2), [source(1, 2)], [])),
                dict(error='Timeout')]
        doc, chunk = report(rows)
        self.assertEqual((doc['n'], chunk['n']), (2, 1))
        self.assertEqual((doc['r10'], chunk['r10']), (.5, 1))
        self.assertFalse(eligible(dict(doc=5, terms='@brak')))
        self.assertFalse(eligible(dict(doc=None)))
        self.assertEqual(report([]), [])

    def test_full_ranking_preserves_selection(self):
        from types import SimpleNamespace
        from .ranking import rank_chunks
        docs = [SimpleNamespace(document=SimpleNamespace(filename='test.txt'), pk=i,
                                document_id=i, section_title='', position=0,
                                text='Informacje o serwerze', vector=[1, 0]) for i in range(1, 62)]
        normal, full = {}, {'full_ranking': True}
        def select(trace):
            return rank_chunks('serwer', [1, 0], docs, trace=trace, advanced=True)
        self.assertEqual(select(normal), select(full))
        self.assertEqual(len(normal['candidates']), 20)
        self.assertEqual(len(full['candidates']), 61)

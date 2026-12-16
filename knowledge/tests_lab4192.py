import unittest
from .error_diagnostics import classify, aggregate


class ErrorDiagnosticsTests(unittest.TestCase):
    def codes(self, **row):
        return [d['code'] for d in classify(dict({'ok': False}, **row))]

    def test_pass(self):
        self.assertEqual(self.codes(ok=True), [])

    def test_retrieval_vs_selection(self):
        self.assertEqual(self.codes(doc=2, sources=[], retrieval_candidates=[]), ['E001'])
        self.assertEqual(self.codes(doc=2, sources=[], retrieval_candidates=[{'document_id':2}]), ['E003'])
        self.assertEqual(self.codes(doc=2, sources=[]), ['E003'])

    def test_chunk(self):
        row=dict(doc=2, ref_chunk=9, present=False, sources=[{'document_id':2,'chunk_id':8}])
        self.assertEqual(self.codes(**row, retrieval_candidates=[]), ['E002'])
        self.assertEqual(self.codes(**row, retrieval_candidates=[{'chunk_id':9}]), ['E003'])

    def test_multiple_signals(self):
        self.assertEqual(self.codes(missing=['A'], numbers=['99'], cite=False, answer='B'), ['E004','E008','E006'])

    def test_citation(self):
        self.assertEqual(self.codes(cite=False, answer='A [8]'), ['E007'])

    def test_refusal(self):
        self.assertEqual(self.codes(terms='@brak', answer='A'), ['E010'])
        self.assertEqual(self.codes(terms='A', answer='Brak informacji', present=True), ['E009'])

    def test_technical(self):
        for error, code in [('PermissionDenied','E014'), ('ReadTimeout','E016'), ('Osiągnięty limit generowania','E011'), ('Brak wyniku OpenAI.','E017'), ('ConnectionError','E012')]:
            with self.subTest(error=error):
                self.assertEqual(self.codes(error=error), [code])

    def test_other(self):
        self.assertEqual(self.codes(negation=True, bad_order=True, expected_intent='FACT', intent='SUMMARY'), ['E015','E018','E013'])
        self.assertEqual(self.codes(), ['E005'])

    def test_legacy_and_aggregate(self):
        rows=[{'ok':False,'missing':['A']},{'ok':False,'missing':['B'],'cite':False},{'ok':True}]
        self.assertEqual([(x['code'],x['count']) for x in aggregate(rows)], [('E004',2),('E008',1)])

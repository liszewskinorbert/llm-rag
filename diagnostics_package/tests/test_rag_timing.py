import unittest
from knowledge.rag_timing import RAGTiming


class TestRAGTiming(unittest.TestCase):
    def test_records_all_stages(self):
        t = RAGTiming()
        for name in ("embedding", "db_fetch", "ranking", "context_build"):
            with t.measure(name):
                sum(range(100))
        report = t.report()
        self.assertEqual(set(report["stages_ms"]),
                         {"embedding", "db_fetch", "ranking", "context_build"})
        self.assertTrue(all(v is not None and v >= 0 for v in report["stages_ms"].values()))
        self.assertGreaterEqual(report["elapsed_ms"], report["search_stages_sum_ms"] - 0.01)

    def test_repeated_stage_accumulates(self):
        t = RAGTiming()
        t.call("ranking", lambda: None)
        first = t.measurements_ms["ranking"]
        t.call("ranking", lambda: None)
        self.assertGreaterEqual(t.measurements_ms["ranking"], first)

    def test_exception_preserves_measurement(self):
        t = RAGTiming()
        with self.assertRaises(ValueError):
            with t.measure("embedding"):
                raise ValueError("bad secret that should not be logged")
        self.assertEqual(t.failures["embedding"], "ValueError")
        self.assertIn("embedding", t.measurements_ms)
        self.assertNotIn("bad secret", str(t.report()))

    def test_missing_stage_not_zero(self):
        t = RAGTiming()
        self.assertIsNone(t.report()["stages_ms"]["db_fetch"])
        self.assertIn("brak pomiaru", t.text())


if __name__ == "__main__":
    unittest.main()

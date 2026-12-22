"""Opt-in numerical check with a local OpenCL implementation, including a software ICD."""

import os
import unittest

from knowledge import radeon
from knowledge.ranking import cosine


@unittest.skipUnless(os.getenv("RAG_TEST_OPENCL") == "1", "Set RAG_TEST_OPENCL=1 to run the OpenCL kernel")
class OpenCLTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pyopencl as cl

        devices = [d for platform in cl.get_platforms() for d in platform.get_devices()]
        # A software CPU device is useful for CI. Application code only selects AMD GPUs.
        cls.engine = radeon.OpenCLRanker(devices[0])

    def test_numeric_agreement_and_tiling(self):
        import numpy as np

        rng = np.random.default_rng(42)
        for queries, count, dim in [(1, 4, 1), (3, 251, 384), (1, 4101, 768), (67, 18, 1025)]:
            with self.subTest(queries=queries, rows=count, size=dim):
                rows = rng.normal(size=(count, dim)).tolist()
                rows[0] = [0.0] * dim
                queries = rng.normal(size=(queries, dim)).tolist()
                rows[1] = [-x for x in queries[0]]
                actual = self.engine.score(queries, rows)
                expected = [max(cosine(v, x) for v in queries) for x in rows]
                np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-5)

    def test_invalid_shapes_cannot_reach_the_kernel(self):
        for matrix in ([[1.0]], [[0, 0], [1]], [[float("nan"), 1]]):
            with self.subTest(rows=matrix), self.assertRaises(ValueError):
                self.engine.score([[1.0, 0.0]], matrix)

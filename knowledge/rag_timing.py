"""Lightweight per-query timing for Django RAG (v4.14.4 diagnostics).

No Django dependency; works with synchronous requests and worker threads.
Timing includes wall-clock wait time (e.g. Ollama HTTP latency).
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Callable, Any
import json
import logging

STAGES = ("embedding", "db_fetch", "ranking", "context_build")
LOGGER = logging.getLogger("knowledge.rag_timing")


@dataclass
class RAGTiming:
    """Use a new instance for every question (never share between requests)."""

    measurements_ms: dict[str, float] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    _start_ns: int = field(default_factory=perf_counter_ns, repr=False)

    @contextmanager
    def measure(self, name: str):
        """Time a sync operation. Time is recorded even if it raises."""
        start = perf_counter_ns()
        try:
            yield
        except Exception as exc:
            self.failures[name] = type(exc).__name__
            raise
        finally:
            elapsed_ms = (perf_counter_ns() - start) / 1_000_000
            self.measurements_ms[name] = round(
                self.measurements_ms.get(name, 0.0) + elapsed_ms, 3
            )

    def call(self, name: str, func: Callable[..., Any], *args, **kwargs):
        with self.measure(name):
            return func(*args, **kwargs)

    def report(self) -> dict:
        stages = {name: self.measurements_ms.get(name) for name in STAGES}
        known_sum = sum(v for v in stages.values() if v is not None)
        total_ms = (perf_counter_ns() - self._start_ns) / 1_000_000
        other_ms = max(0.0, total_ms - sum(self.measurements_ms.values()))
        return {
            "stages_ms": stages,
            "generation_ms": self.measurements_ms.get("generation"),
            "search_stages_sum_ms": round(known_sum, 3),
            "other_measured_ms": {
                k: v for k, v in self.measurements_ms.items()
                if k not in STAGES and k != "generation"
            },
            "other_uninstrumented_ms": round(other_ms, 3),
            "elapsed_ms": round(total_ms, 3),
            "failures": dict(self.failures),
        }

    def log(self, *, logger=None):
        """Log only timings, not prompts, document contents or private data."""
        (logger or LOGGER).info("rag_timing %s", json.dumps(self.report(), ensure_ascii=False))

    def text(self) -> str:
        stages = self.report()["stages_ms"]
        def fmt(name: str) -> str:
            value = stages[name]
            return f"{value:.0f} ms" if value is not None else "brak pomiaru"
        return (f"Embedding: {fmt('embedding')} · "
                f"Baza: {fmt('db_fetch')} · "
                f"Ranking: {fmt('ranking')} · "
                f"Kontekst: {fmt('context_build')}")

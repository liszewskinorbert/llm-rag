"""Testy regresji RAG: słowa kontrolne i trafienie w dokument, nie prawda semantyczna."""
import time
import uuid
from django.db import transaction
from .models import EvaluationCase, EvaluationResult
from .rag import ask_with_diagnostics


def check_terms(answer, expected_terms):
    terms = [t.strip().casefold() for t in expected_terms.split(';') if t.strip()]
    return bool(terms) and all(t in answer.casefold() for t in terms)


def evaluate_case(case, run_id=None):
    run_id = run_id or uuid.uuid4()
    start = time.perf_counter()
    try:
        answer, sources, diagnostics = ask_with_diagnostics(case.owner, case.question, bypass_cache=True, evaluation=True)
        error = ''
    except Exception as exc:
        answer, sources, diagnostics, error = '', [], {}, str(exc)[:1000]
    source_ok = None if not case.expected_document_id else any(
        s.get('document_id') == case.expected_document_id for s in sources)
    return EvaluationResult.objects.create(case=case, run_id=run_id, answer=answer,
        terms_passed=check_terms(answer, case.expected_terms) if not error else False,
        source_passed=source_ok, elapsed_ms=round((time.perf_counter()-start)*1000),
        sources=sources, error=error)

"""Wyszukiwanie hybrydowe w ramach dokumentów zalogowanego użytkownika.

Uwaga: ranking wykonuje się w Pythonie, przeznaczony do małych lokalnych zbiorów.
"""
import math
import hashlib
import json
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path
from docx import Document as WordDocument
from pypdf import PdfReader
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from .ingestion import prepare_document, PARSER_VERSION
from .models import Chunk, Document, AnswerCache, QueryLog
from .ai_providers import embeddings, answer, llm_identifier, embedding_identifier, llm_provider, configuration_signature, ai_scope
from .ranking import RANKING_VERSION, rank_chunks
from .rag_timing import RAGTiming
from .answer_quality import evaluate_answer, QUALITY_VERSION
from .usage_monitor import capture_calls, summarize_calls, persist_calls, usage_totals

ALLOWED = {'.txt', '.md', '.pdf', '.docx'}


def read_sections(path):
    """Zwraca [(tekst, strona_pdf|None)]. Numeracja stron: od 1."""
    extension = Path(path).suffix.lower()
    if extension not in ALLOWED:
        raise ValueError('Niedozwolony format dokumentu.')
    if extension in {'.txt', '.md'}:
        with open(path, encoding='utf-8-sig') as stream:
            return [(stream.read(), None)]
    if extension == '.pdf':
        return [(page.extract_text() or '', i) for i, page in enumerate(PdfReader(path).pages, 1)]
    doc = WordDocument(path)
    # W DOCX nie ma wiarygodnych numerów stron bez renderowania dokumentu.
    text = '\n'.join(p.text for p in doc.paragraphs if p.text.strip())
    table_rows = [' | '.join(cell.text for cell in row.cells) for table in doc.tables for row in table.rows]
    return [(text + ('\n' + '\n'.join(table_rows) if table_rows else ''), None)]


def read_document(path):
    return '\n'.join(text for text, _ in read_sections(path))


def split_text(text, size=1100, overlap=180):
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError('Parametry chunkowania są nieprawidłowe.')
    text = ' '.join(text.split())
    chunks = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            boundary = text.rfind(' ', start + size // 2, end)
            if boundary > start:
                end = boundary
        part = text[start:end].strip()
        if part:
            chunks.append(part)
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    den = math.sqrt(sum(x*x for x in a)) * math.sqrt(sum(x*x for x in b))
    return sum(x*y for x, y in zip(a, b)) / den if den else 0.0


def tokenize(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    return re.findall(r'[^\W_]+(?:[-./][^\W_]+)*', text, flags=re.UNICODE)


def lexical_score(query, text):
    """Prosty wynik trafności słów (0..1), przydatny dla numerów i identyfikatorów."""
    q = Counter(tokenize(query))
    t = Counter(tokenize(text))
    if not q:
        return 0.0
    matched = sum(min(q[word], t[word]) for word in q)
    return matched / sum(q.values())


def index_document(document):
    with ai_scope(document.owner):
        return _index_document_scoped(document)


def _index_document_scoped(document):
    """Indeksacja w procesie roboczym; zachowuje poprzednie chunki do czasu sukcesu."""
    document.status = 'processing'
    document.error = ''
    document.save(update_fields=['status', 'error'])
    try:
        markdown, parts = prepare_document(
            document.file.path,
            size=settings.RAG_CHUNK_SIZE,
            overlap=settings.RAG_CHUNK_OVERLAP,
        )
        vectors = []
        for i in range(0, len(parts), 8):
            vectors.extend(embeddings([text for text, _, _ in parts[i:i+8]]))
        if len(vectors) != len(parts):
            raise ValueError('Niepoprawna liczba embeddingów.')
        with transaction.atomic():
            document.chunks.all().delete()
            Chunk.objects.bulk_create([
                Chunk(document=document, position=i, text=part, vector=vector,
                      page_number=page, section_title=title)
                for i, ((part, page, title), vector) in enumerate(zip(parts, vectors))
            ])
            document.index_revision += 1
            document.status = 'ready'
            document.chunk_count = len(parts)
            document.embedding_model = embedding_identifier()
            document.normalized_text = markdown
            document.parser_version = PARSER_VERSION
            document.indexed_at = timezone.now()
            document.save(update_fields=['status', 'chunk_count', 'embedding_model',
                                         'index_revision', 'normalized_text', 'parser_version', 'indexed_at'])
    except Exception as exc:
        document.status = 'failed'
        document.error = str(exc)[:2000]
        document.save(update_fields=['status', 'error'])
        raise


def _knowledge_signature(user):
    """Podpis treści dostępnych temu użytkownikowi, bez czytania wszystkich wektorów."""
    docs = Document.objects.filter(owner=user, status='ready', embedding_model=embedding_identifier())
    parts = list(docs.order_by('pk').values_list('pk', 'index_revision'))
    return parts


def _cache_key(user, question):
    payload = {
        'question': ' '.join(question.split()).casefold(),
        'model': llm_identifier(),
        'provider': llm_provider(),
        'embedding': embedding_identifier(),
        'top_k': settings.RAG_TOP_K,
        'min_sim': settings.RAG_MIN_SIMILARITY,
        'knowledge': _knowledge_signature(user),
        'prompt_version': 'v4.14-ranking',
        'quality_version': QUALITY_VERSION,
        'ranking_version': RANKING_VERSION,
        'ranking_max_sources': getattr(settings, 'RAG_DYNAMIC_MAX_SOURCES', 5),
        'ranking_relative_cutoff': getattr(settings, 'RAG_RANKING_RELATIVE_CUTOFF', 0.44),
        'ranking_context_char_budget': getattr(settings, 'RAG_CONTEXT_CHAR_BUDGET', 6500),
        'config_revision': configuration_signature(),
        'candidate_limit': getattr(settings, 'RAG_CANDIDATES', 20),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def _save_query(user, question, result, sources, diagnostics, request_key=None):
    """Co najwyżej jeden wpis historii na użytkownika, pytanie, model i wersję wiedzy.

    Stare rekordy bez request_key pozostają nietknięte, aby nie utracić ocen.
    Ostateczna blokada duplikatów jest również na poziomie bazy danych.
    """
    data = dict(
        question=question, answer=result, sources=sources,
        model_name=diagnostics['model'],
        searched_chunks=diagnostics['chunk_count'],
        selected_chunks=diagnostics['selected_count'],
        search_ms=diagnostics['search_ms'],
        generation_ms=diagnostics['generation_ms'],
        total_ms=diagnostics['total_ms'],
        cache_hit=diagnostics['cache_hit'],
    )
    if request_key is None:
        return QueryLog.objects.create(owner=user, **data)
    record, _ = QueryLog.objects.get_or_create(
        owner=user, request_key=request_key, defaults=data)
    return record


def ask_with_diagnostics(user, question):
    with ai_scope(user):
        return _ask_with_diagnostics_scoped(user, question)


def _ask_with_diagnostics_scoped(user, question):
    """Answer with per-stage timings; keep the existing public return contract.

    Per-stage timings are returned to the view and logged, NOT saved as new
    QueryLog database fields. A cache hit skips all measured pipeline stages.
    """
    from .ai_providers import _ensure_enabled

    _ensure_enabled()  # Blokuje także odpowiedzi zwracane z cache.
    start = time.perf_counter()
    timing = RAGTiming()

    key = _cache_key(user, question)
    cached = AnswerCache.objects.filter(owner=user, cache_key=key).first()
    if cached:
        elapsed = round((time.perf_counter() - start) * 1000)
        diagnostics = {
            'chunk_count': 0,
            'selected_count': len(cached.sources),
            'search_ms': 0,
            'generation_ms': 0,
            'total_ms': elapsed,
            'model': llm_identifier(),
            'provider': llm_provider(),
            'cache_hit': True,
            'ranking': RANKING_VERSION,
        }
        _add_stage_diagnostics(diagnostics, timing)
        diagnostics['usage'] = {'from_cache': True, 'calls': 0, 'cost_usd': '0'}
        diagnostics['usage_totals'] = _safe_usage_totals(user.pk)
        diagnostics['quality_ms'] = None
        diagnostics['quality'] = {
            'status': 'not_checked', 'warnings': [],
            'note': 'Odpowiedź z cache. Analiza źródeł nie była ponownie wykonywana.',
        }
        entry = _save_query(user, question, cached.answer, cached.sources,
                            diagnostics, request_key=key)
        diagnostics['query_id'] = entry.pk
        diagnostics['duplicate'] = True
        timing.log()
        return entry.answer, entry.sources, diagnostics

    # Force evaluation of the ORM queryset INSIDE the measured block.
    with timing.measure('db_fetch'):
        docs = list(Chunk.objects.filter(
            document__owner=user,
            document__status='ready',
            document__embedding_model=embedding_identifier(),
        ).select_related('document'))

    diagnostics = {
        'chunk_count': len(docs), 'selected_count': 0,
        'search_ms': 0, 'generation_ms': 0, 'total_ms': 0,
        'model': llm_identifier(), 'provider': llm_provider(),
        'cache_hit': False, 'ranking': RANKING_VERSION,
    }
    selected = []
    sources = []
    if not docs:
        result = 'Brak zaindeksowanych dokumentów dla wybranego modelu embeddingowego.'
    else:
        # Includes local embedding computation AND any HTTP wait for Ollama.
        with timing.measure('embedding'):
            query_vector = embeddings([question])[0]

        with timing.measure('ranking'):
            selected = rank_chunks(
                question, query_vector, docs,
                top_k=max(settings.RAG_TOP_K,
                          getattr(settings, 'RAG_DYNAMIC_MAX_SOURCES', 5)),
                relative_cutoff=getattr(settings, 'RAG_RANKING_RELATIVE_CUTOFF', 0.44),
                context_char_budget=getattr(settings, 'RAG_CONTEXT_CHAR_BUDGET', 6500),
                candidate_limit=getattr(settings, 'RAG_CANDIDATES', 20),
                min_similarity=settings.RAG_MIN_SIMILARITY,
            )

        diagnostics['selected_count'] = len(selected)
        # Build BOTH displayed source references and LLM context here.
        with timing.measure('context_build'):
            sources = [{
                'number': i, 'document_id': c.document_id,
                'filename': c.document.filename,
                'position': c.position + 1,
                'page_number': c.page_number,
                'section_title': c.section_title,
                'score': round(sim, 3), 'lexical_score': round(lex, 3),
                'bm25': details['bm25'],
                'ranking_score': details['ranking_score'],
                'exact_identifier': details['exact_identifier'],
                'excerpt': c.text[:1000],
            } for i, (sim, lex, c, details) in enumerate(selected, 1)]
            context = '\n\n'.join(
                f'[{i}] {c.document.filename}' +
                (f', strona {c.page_number}' if c.page_number else '') +
                f', sekcja {c.section_title or "bez nagłówka"}, fragment {c.position+1}:\n{c.text}'
                for i, (_, _, c, _) in enumerate(selected, 1)
            ) if selected else ''

        # Like the previous search_ms, this includes pre-search overhead such as
        # key creation. It now also includes context preparation.
        diagnostics['search_ms'] = round((time.perf_counter() - start) * 1000)
        if not selected:
            result = 'Nie znalazłem odpowiedzi w udostępnionych dokumentach.'
        else:
            with capture_calls() as usage_calls:
                with timing.measure('generation'):
                    result = answer(question, context) or 'Model nie zwrócił odpowiedzi.'
            diagnostics['generation_ms'] = round(timing.measurements_ms['generation'])
            diagnostics['usage'] = summarize_calls(usage_calls)
            if usage_calls:
                try:
                    persist_calls(_usage_db_path(), user.pk, key, usage_calls)
                except Exception:
                    # Brak dostępu do pliku metryk nie może blokować odpowiedzi RAG.
                    diagnostics['usage_storage_error'] = True

    quality_start = time.perf_counter()
    diagnostics['quality'] = evaluate_answer(question, result, sources, selected, docs)
    diagnostics['quality_ms'] = round((time.perf_counter() - quality_start) * 1000, 2)
    diagnostics['total_ms'] = round((time.perf_counter() - start) * 1000)
    diagnostics.setdefault('usage', summarize_calls([]))
    diagnostics['usage_totals'] = _safe_usage_totals(user.pk)
    _add_stage_diagnostics(diagnostics, timing)

    # Keep existing cache + QueryLog persistence (no schema migration).
    if sources and selected:
        AnswerCache.objects.update_or_create(
            owner=user, cache_key=key,
            defaults={'answer': result, 'sources': sources},
        )
    entry = _save_query(user, question, result, sources, diagnostics,
                        request_key=key)
    diagnostics['query_id'] = entry.pk
    diagnostics['duplicate'] = (entry.answer != result or entry.question != question)
    timing.log()
    return entry.answer, entry.sources, diagnostics


def _add_stage_diagnostics(diagnostics, timing):
    """Flatten stage times for Django templates while retaining full report."""
    report = timing.report()
    stages = report['stages_ms']
    diagnostics['timings_ms'] = stages
    diagnostics['embedding_ms'] = stages['embedding']
    diagnostics['db_fetch_ms'] = stages['db_fetch']
    diagnostics['ranking_ms'] = stages['ranking']
    diagnostics['context_build_ms'] = stages['context_build']
    # Distinguish an unavailable timing (None) from a real 0.0 ms measurement.
    diagnostics['timing_other_ms'] = report['other_uninstrumented_ms']
    diagnostics['timing_failures'] = report['failures']

def ask(user, question):
    """Zachowuje starą sygnaturę API (odpowiedź, źródła)."""
    result, sources, _ = ask_with_diagnostics(user, question)
    return result, sources


def _usage_db_path():
    return getattr(settings, 'RAG_USAGE_DB_PATH', settings.BASE_DIR / 'rag_usage_private.sqlite3')


def _safe_usage_totals(owner_id):
    try:
        return usage_totals(_usage_db_path(), owner_id)
    except Exception:
        return None

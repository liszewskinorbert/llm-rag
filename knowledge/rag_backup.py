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
    from .ai_providers import _ensure_enabled
    _ensure_enabled()  # Blokuje także odpowiedzi zwracane z cache.
    start = time.perf_counter()
    key = _cache_key(user, question)
    cached = AnswerCache.objects.filter(owner=user, cache_key=key).first()
    if cached:
        elapsed = round((time.perf_counter()-start)*1000)
        diagnostics = {
            'chunk_count': 0, 'selected_count': len(cached.sources),
            'search_ms': 0, 'generation_ms': 0, 'total_ms': elapsed,
            'model': llm_identifier(),
        'provider': llm_provider(), 'cache_hit': True,
            'ranking': RANKING_VERSION,
        }
        entry = _save_query(user, question, cached.answer, cached.sources, diagnostics, request_key=key)
        diagnostics['query_id'] = entry.pk
        diagnostics['duplicate'] = True
        return entry.answer, entry.sources, diagnostics

    docs = list(Chunk.objects.filter(document__owner=user, document__status='ready',
               document__embedding_model=embedding_identifier()).select_related('document'))
    diagnostics = {'chunk_count': len(docs), 'selected_count': 0,
                   'search_ms': 0, 'generation_ms': 0, 'total_ms': 0,
                   'model': llm_identifier(),
        'provider': llm_provider(), 'cache_hit': False,
                   'ranking': RANKING_VERSION}
    if not docs:
        result, sources = 'Brak zaindeksowanych dokumentów dla wybranego modelu embeddingowego.', []
    else:
        query_vector = embeddings([question])[0]
        selected = rank_chunks(
            question, query_vector, docs,
            top_k=max(settings.RAG_TOP_K, getattr(settings, 'RAG_DYNAMIC_MAX_SOURCES', 5)),
            relative_cutoff=getattr(settings, 'RAG_RANKING_RELATIVE_CUTOFF', 0.44),
            context_char_budget=getattr(settings, 'RAG_CONTEXT_CHAR_BUDGET', 6500),
            candidate_limit=getattr(settings, 'RAG_CANDIDATES', 20),
            min_similarity=settings.RAG_MIN_SIMILARITY,
        )
        diagnostics['selected_count'] = len(selected)
        diagnostics['search_ms'] = round((time.perf_counter()-start)*1000)
        sources = [{
            'number': i, 'document_id': c.document_id, 'filename': c.document.filename,
            'position': c.position+1, 'page_number': c.page_number, 'section_title': c.section_title,
            'score': round(sim, 3), 'lexical_score': round(lex, 3),
            'bm25': details['bm25'], 'ranking_score': details['ranking_score'],
            'exact_identifier': details['exact_identifier'],
            'excerpt': c.text[:1000],
        } for i, (sim, lex, c, details) in enumerate(selected, 1)]
        if not selected:
            result = 'Nie znalazłem odpowiedzi w udostępnionych dokumentach.'
        else:
            context = '\n\n'.join(
                f'[{i}] {c.document.filename}' + (f', strona {c.page_number}' if c.page_number else '') +
                f', sekcja {c.section_title or "bez nagłówka"}, fragment {c.position+1}:\n{c.text}'
                for i, (_, _, c, _) in enumerate(selected, 1)
            )
            gen_start = time.perf_counter()
            result = answer(question, context) or 'Model nie zwrócił odpowiedzi.'
            diagnostics['generation_ms'] = round((time.perf_counter()-gen_start)*1000)
    diagnostics['total_ms'] = round((time.perf_counter()-start)*1000)
    # Cache zapisujemy po prawidłowym wygenerowaniu odpowiedzi z wybranych źródeł.
    # Nie uzależniamy zapisu od zaokrąglonego czasu generowania (może wynosić 0 ms).
    if sources and selected:
        AnswerCache.objects.update_or_create(owner=user, cache_key=key,
            defaults={'answer': result, 'sources': sources})
    entry = _save_query(user, question, result, sources, diagnostics, request_key=key)
    diagnostics['query_id'] = entry.pk
    diagnostics['duplicate'] = (entry.answer != result or entry.question != question)
    return entry.answer, entry.sources, diagnostics


def ask(user, question):
    """Zachowuje starą sygnaturę API (odpowiedź, źródła)."""
    result, sources, _ = ask_with_diagnostics(user, question)
    return result, sources

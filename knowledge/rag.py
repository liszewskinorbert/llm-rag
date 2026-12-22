# cpu_rag department ACL v1
"""Wyszukiwanie hybrydowe w ramach dokumentów zalogowanego użytkownika.

Ranking może opcjonalnie używać OpenCL do porównywania wektorów.
"""
import math
import os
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
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from .ingestion import prepare_document, PARSER_VERSION, SUPPORTED
from .models import Chunk, Document, AnswerCache, QueryLog
from .department_acl import department_filter, scope_token, sources_allowed, allow_model_data, data_model_scope
from .ai_providers import embeddings, answer, llm_identifier, embedding_identifier, llm_provider, configuration_signature, ai_scope, local_test_scope
from . import ai_routing as routing
from .routing_core import answer_warnings, priority_sla_missing
from . import morphology
from .ranking import RANKING_VERSION, rank_chunks
from .advanced_rag import VERSION as ADVANCED_VERSION, clean_answer, procedure_missing, plan
from .rag_timing import RAGTiming
from .answer_quality import evaluate_answer, QUALITY_VERSION
from .usage_monitor import capture_calls, summarize_calls, persist_calls, usage_totals

ALLOWED = SUPPORTED


def read_sections(path):
    """Zwraca [(tekst, strona_pdf|None)]. Numeracja stron: od 1."""
    extension = Path(path).suffix.lower()
    if extension not in ALLOWED:
        raise ValueError('Niedozwolony format dokumentu.')
    if extension in {'.csv', '.xlsx'}:
        return [(prepare_document(path)[0], None)]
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


def index_document(document, *, upgrade=False):
    """Replace an index atomically. An AI upgrade keeps the text index online."""
    with data_model_scope(document.owner), local_test_scope():
        return _index_document_scoped(document, upgrade=upgrade)


def _index_document_scoped(document, *, upgrade=False):
    from .document_import import is_local
    from .ingestion import reviewed_parts
    from .knowledge_review import canonical, check_index, digest

    if upgrade and document.status != 'ready':
        raise ValueError('Indeks tekstowy nie jest gotowy.')
    try:
        review = check_index(document)
    except Exception as exc:
        if not upgrade:
            document.status = "review"
            document.error = str(exc)[:2000]
            document.save(update_fields=["status", "error"])
        raise
    if not upgrade:
        document.status = 'processing'
        document.error = ''
        document.save(update_fields=['status', 'error'])
    try:
        markdown = review.draft
        layout = review.report.get('layout') if is_local(review) else None
        if not layout and document.filename.lower().endswith('.pdf') and markdown == review.original:
            layout = []
            parsed, _ = prepare_document(document.file.path, layout=layout)
            if parsed != markdown:
                layout = None
        parts = reviewed_parts(markdown, layout, settings.RAG_CHUNK_SIZE, settings.RAG_CHUNK_OVERLAP)
        if not parts:
            raise ValueError("Zatwierdzona treść jest pusta.")
        mode = 'hybrid' if upgrade else document.index_mode
        if mode == 'text':
            model = ''
            vectors = [[] for _ in parts]
        else:
            from .ai_providers import embedding_provider
            from .embedding_cache import document_embeddings
            if embedding_provider() != 'ollama':
                raise PermissionDenied('Indeksowanie wymaga lokalnych embeddingów.')
            allow_model_data(embedding_provider())
            model = embedding_identifier()
            vectors = document_embeddings(document, [text for text, _, _ in parts], embeddings)
            if len(vectors) != len(parts) or model != embedding_identifier():
                raise ValueError('Model lub liczba embeddingów zmieniły się podczas indeksowania.')
        with transaction.atomic():
            from .conflict_resolution import retire_merged, assert_fresh
            current = Document.objects.select_for_update().get(pk=document.pk)
            if (current.status != document.status or current.index_revision != document.index_revision
                    or current.department_id != document.department_id or current.owner_id != document.owner_id
                    or current.index_mode != document.index_mode):
                raise ValueError('Dokument zmienił się podczas pracy.')
            latest = check_index(current)
            if latest.pk != review.pk or latest.updated_at != review.updated_at:
                raise ValueError('Akceptacja zmieniła się podczas indeksowania.')
            assert_fresh(current, latest.report, lock=True)
            document.chunks.all().delete()
            Chunk.objects.bulk_create([
                Chunk(document=document, position=i, text=part, vector=vector,
                      page_number=page, section_title=title)
                for i, ((part, page, title), vector) in enumerate(zip(parts, vectors))
            ])
            document.index_revision += 1
            document.status, document.error = 'ready', ''
            document.chunk_count = len(parts)
            document.index_mode = mode
            document.embedding_model = model
            document.normalized_text = markdown
            document.published_hash = digest(canonical(markdown))
            document.parser_version = PARSER_VERSION
            document.indexed_at = timezone.now()
            document.save(update_fields=['status', 'error', 'chunk_count', 'embedding_model',
                                         'index_mode', 'index_revision', 'normalized_text', 'published_hash',
                                         'parser_version', 'indexed_at'])
            retire_merged(current, latest.report)
            if is_local(latest) and latest.report.get("replaces"):
                from .document_versions import retire_previous_upload
                retire_previous_upload(current, latest)
    except Exception as exc:
        if not upgrade:
            Document.objects.filter(pk=document.pk, status='processing').update(
                status='failed', error=str(exc)[:2000])
            document.refresh_from_db()
        raise


def _knowledge_signature(user, document_id=None):
    """Podpis treści dostępnych temu użytkownikowi, bez czytania wszystkich wektorów."""
    docs = Document.objects.filter(department_filter(user), status='ready', embedding_model=embedding_identifier())
    if document_id is not None:
        docs = docs.filter(pk=document_id)
    parts = list(docs.order_by('pk').values_list('pk', 'index_revision'))
    return parts


def grounded_enabled():
    return getattr(settings, 'RAG_GROUNDED', os.getenv('RAG_GROUNDED', '1') == '1')


def _cache_key(user, question, *, document_id=None):
    payload = {
        'department_acl': scope_token(user),
        'question': ' '.join(question.split()).casefold(),
        'model': llm_identifier(),
        'provider': llm_provider(),
        'embedding': embedding_identifier(),
        'top_k': settings.RAG_TOP_K,
        'min_sim': settings.RAG_MIN_SIMILARITY,
        'knowledge': _knowledge_signature(user, document_id),
        'document_id': document_id,
        'prompt_version': ADVANCED_VERSION + '-41933',
        'routing_version': routing.VERSION,
        'advanced_enabled': getattr(settings, 'RAG_ADVANCED_ENABLED', True),
        'grounded': grounded_enabled(),
        'advanced_retry': getattr(settings, 'RAG_ADVANCED_RETRY', False),
        'advanced_vector_variants': getattr(settings, 'RAG_ADVANCED_VECTOR_VARIANTS', False),
        'quality_version': QUALITY_VERSION,
        'ranking_version': RANKING_VERSION,
        'morfeusz2': morphology.state()[1],
        'ranking_max_sources': getattr(settings, 'RAG_DYNAMIC_MAX_SOURCES', 5),
        'ranking_relative_cutoff': getattr(settings, 'RAG_RANKING_RELATIVE_CUTOFF', 0.44),
        'ranking_context_char_budget': getattr(settings, 'RAG_CONTEXT_CHAR_BUDGET', 6500),
        'config_revision': configuration_signature(),
        'candidate_limit': getattr(settings, 'RAG_CANDIDATES', 20),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def _save_query(user, question, result, sources, diagnostics, request_key=None, *, document_id=None):
    """Zachowaj oceny poprzednich wersji. Historia nie wybiera odpowiedzi."""
    data = dict(
        acl_scope=diagnostics.get('_acl_scope') or scope_token(user),
        target_document_id=document_id,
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
        return QueryLog.objects.create(owner=user, **data), True

    with transaction.atomic():
        current, created = QueryLog.objects.select_for_update().get_or_create(
            owner=user, request_key=request_key, defaults=data)
        if created or (current.answer == result and current.sources == sources
                       and current.acl_scope == data['acl_scope'] and current.target_document_id == document_id):
            return current, created
        # Zwolnij klucz, pozostawiając treść i ocenę przy starej wersji.
        current.request_key = None
        current.save(update_fields=['request_key'])
        return QueryLog.objects.create(owner=user, request_key=request_key, **data), True


def ask_with_diagnostics(user, question, *, bypass_cache=False, detailed=False, cloud_consent=False, evaluation=False, document_id=None):
    # Record configured provider BEFORE forcing local embeddings/retrieval. A separate
    # gateway may call OpenAI only after all selected chunks and the request are checked.
    configured = routing.configured_model(user)
    with ai_scope(user), local_test_scope():
        return _ask_with_diagnostics_scoped(user, question, bypass_cache=bypass_cache, detailed=detailed,
                                            configured=configured, cloud_consent=cloud_consent is True, evaluation=evaluation,
                                            document_id=document_id)


def citation_only(text):
    return bool(re.search(r'\[\s*\d+\s*\]', text)) and not re.search(
        r'\w', re.sub(r'\[\s*\d+\s*\]', '', text))


def retrieve_only(user, question):
    """Run the same ranking and compaction as chat, without entering generation."""
    with ai_scope(user), local_test_scope():
        return _ask_with_diagnostics_scoped(
            user, question, detailed=True, evaluation=True, retrieval_only=True)


def _ask_with_diagnostics_scoped(user, question, *, bypass_cache=False, detailed=False,
                                 configured=None, cloud_consent=False, evaluation=False, retrieval_only=False, document_id=None):
    """Answer with per-stage timings; keep the existing public return contract.

    Per-stage timings are returned to the view and logged, NOT saved as new
    QueryLog database fields. A cache hit skips all measured pipeline stages.
    """
    from .ai_providers import _ensure_enabled, embedding_provider

    if evaluation:
        bypass_cache = True
    _ensure_enabled()  # Blokuje także odpowiedzi zwracane z cache.
    acl_at_start = scope_token(user)
    if llm_provider() != 'ollama' or embedding_provider() != 'ollama':
        raise PermissionDenied('Wyszukiwanie i lokalna ścieżka RAG wymagają Ollamy.')
    allow_model_data(llm_provider())
    allow_model_data(embedding_provider())
    configured = configured or {'provider': 'unavailable', 'model': 'Nieznany'}
    route_info = {'version': routing.VERSION, 'configured_provider': configured['provider'],
                  'configured_model': configured['model'], 'cloud_requested': cloud_consent,
                  'cloud_allowed': False, 'embedding_provider': embedding_provider(),
                  'embedding_model': embedding_identifier(), 'departments': [],
                  'reason': 'Brak zgody na chmurę dla bieżącego pytania.',
                  'actual_provider': 'none', 'actual_model': '', 'api_calls': [],
                  'answer_from_cache': False}
    start = time.perf_counter()
    timing = RAGTiming()

    key = _cache_key(user, question, document_id=document_id)
    # Cloud requests must perform retrieval and authorization BEFORE reading any cache.
    cached = None if bypass_cache or cloud_consent else AnswerCache.objects.filter(owner=user, cache_key=key).first()
    cache_write = not bypass_cache and not cloud_consent
    if cached and cached.sources and sources_allowed(user, cached.sources) and scope_token(user) == acl_at_start:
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
            '_acl_scope': acl_at_start,
            'ranking': RANKING_VERSION,
        }
        route_info.update(actual_provider='cache', actual_model='', answer_from_cache=True,
                          reason='Lokalna odpowiedź z cache; nie wywołano modelu.')
        diagnostics['routing'] = route_info
        _add_stage_diagnostics(diagnostics, timing)
        diagnostics['usage'] = {'from_cache': True, 'calls': 0, 'cost_usd': '0'}
        diagnostics['usage_totals'] = _safe_usage_totals(user.pk)
        diagnostics['quality_ms'] = None
        diagnostics['quality'] = {
            'status': 'not_checked', 'warnings': [],
            'note': 'Odpowiedź z cache. Analiza źródeł nie była ponownie wykonywana.',
        }
        entry, created = _save_query(user, question, cached.answer, cached.sources,
                            diagnostics, request_key=key, document_id=document_id)
        diagnostics['query_id'] = entry.pk
        diagnostics['duplicate'] = not created
        timing.log()
        return cached.answer, cached.sources, diagnostics

    # Force evaluation of the ORM queryset INSIDE the measured block.
    with timing.measure('db_fetch'):
        chunks = Chunk.objects.filter(
            department_filter(user, "document__"), document__status='ready',
            document__embedding_model=embedding_identifier(), document__index_mode='hybrid',
        )
        if document_id is not None:
            chunks = chunks.filter(document_id=document_id)
        # Loading the full normalized source for every chunk is quadratic on long documents.
        docs = list(chunks.select_related('document', 'document__department')
                    .defer('document__normalized_text', 'document__error'))

    diagnostics = {
        'chunk_count': len(docs), 'selected_count': 0,
        'search_ms': 0, 'generation_ms': 0, 'total_ms': 0,
        'model': llm_identifier(), 'provider': llm_provider(),
        'cache_hit': False, 'ranking': RANKING_VERSION,
    }
    selected = []
    sources = []
    trace = {'full_ranking': True} if retrieval_only else {}
    advanced = getattr(settings, "RAG_ADVANCED_ENABLED", True)
    diagnostics['routing'] = route_info
    diagnostics["cache_bypassed"] = bypass_cache
    diagnostics["advanced_version"] = ADVANCED_VERSION if advanced else "legacy"
    if retrieval_only and not docs:
        return [], []
    if not docs:
        route_info['reason'] = 'Brak zaindeksowanych źródeł — nie wywołano LLM.'
        result = 'Brak zaindeksowanych dokumentów dla wybranego modelu embeddingowego.'
    else:
        # Includes local embedding computation AND any HTTP wait for Ollama.
        with timing.measure('embedding'):
            variants = plan(question)['variants'] if (advanced and embedding_provider() == 'ollama' and getattr(settings, 'RAG_ADVANCED_VECTOR_VARIANTS', False)) else [question]
            query_vectors = embeddings(variants)
            query_vector = query_vectors[0]
            diagnostics['embedded_query_count'] = len(query_vectors)

        with timing.measure('ranking'):
            selected = rank_chunks(
                question, query_vector, docs,
                top_k=max(settings.RAG_TOP_K,
                          getattr(settings, 'RAG_DYNAMIC_MAX_SOURCES', 5)),
                relative_cutoff=getattr(settings, 'RAG_RANKING_RELATIVE_CUTOFF', 0.44),
                context_char_budget=getattr(settings, 'RAG_CONTEXT_CHAR_BUDGET', 6500),
                candidate_limit=getattr(settings, 'RAG_CANDIDATES', 20),
                min_similarity=settings.RAG_MIN_SIMILARITY,
                advanced=advanced, trace=trace if detailed else None,
                variant_vectors=query_vectors[1:], lemma=morphology.state()[0], metrics=diagnostics,
            )

        from .compact419 import compact, intent
        diagnostics['intent'] = intent(question)
        diagnostics['before_compact'] = len(selected)
        if advanced:
            ranked = selected
            selected = compact(question, ranked)
            if grounded_enabled() and not cloud_consent:
                from .relations41933 import relation, preserve
                kind, _ = relation(question)
                if kind == 'list' and diagnostics['intent'] in ('FACT','DETAILED'):
                    diagnostics['intent'] = 'LIST'
                if kind and diagnostics['intent'] in ('FACT','IDENTIFIER','LIST'):
                    selected = preserve(question, ranked, selected)
        diagnostics['selected_count'] = len(selected)
        if retrieval_only:
            candidates = trace.get('candidates', [])
            final = [dict(document_id=c.document_id, chunk_id=c.pk) for _, _, c, _ in selected]
            if scope_token(user) != acl_at_start or not sources_allowed(user, candidates + final):
                raise PermissionDenied('Uprawnienia do dokumentów uległy zmianie.')
            return candidates, final
        # Build BOTH displayed source references and LLM context here.
        with timing.measure('context_build'):
            sources = [{
                'number': i, 'document_id': c.document_id, 'chunk_id': c.pk,
                'filename': c.document.filename,
                'position': c.position + 1,
                'page_number': c.page_number,
                'section_title': c.section_title,
                'score': round(sim, 3), 'lexical_score': round(lex, 3),
                'bm25': details['bm25'],
                'morph_bm25': details.get('morph_bm25', 0),
                'intent_score': details.get('intent_score', 0),
                'coverage': details.get('coverage', 0),
                'variant_cosine': details.get('variant_cosine', 0),
                'base_score': details.get('base_score', details['ranking_score']),
                'ranking_score': details['ranking_score'],
                'exact_identifier': details['exact_identifier'],
                'excerpt': c.text[:1000],
            } for i, (sim, lex, c, details) in enumerate(selected, 1)]
            context = routing.render_context(selected)

        if evaluation:
            for src, (_, _, chunk, _) in zip(sources, selected):
                src['excerpt'] = chunk.text
        if detailed:
            diagnostics['advanced_trace'] = trace
            diagnostics['llm_context'] = context
            from .ai_providers import _prompts
            diagnostics['logical_system'], diagnostics['logical_prompt'] = _prompts(question, context)
        # Like the previous search_ms, this includes pre-search overhead such as
        # key creation. It now also includes context preparation.
        diagnostics['search_ms'] = round((time.perf_counter() - start) * 1000)
        if not selected:
            route_info['reason'] = 'Brak dopasowanych źródeł — nie wywołano LLM.'
            result = 'Nie znalazłem odpowiedzi w udostępnionych dokumentach.'
        else:
            if scope_token(user) != acl_at_start or not sources_allowed(user, sources):
                raise PermissionDenied('Uprawnienia do dokumentów uległy zmianie.')
            route = routing.authorize_cloud(user, configured, cloud_consent, question, context,
                                            selected, sources, acl_at_start)
            route_info.update(cloud_allowed=route.allowed, reason=route.reason,
                              departments=list(route.departments))
            with capture_calls() as usage_calls:
                with timing.measure('generation'):
                    if route.allowed:
                        # Authorize the exact context first, then use a distinct OpenAI cache key.
                        key = routing.cache_key(key, question, context, route)
                        diagnostics.update(provider='openai', model='openai:'+route.model)
                        route_info['expected_model'] = route.model
                        if detailed:
                            diagnostics['logical_system'], diagnostics['logical_prompt'] = routing.cloud_prompts(question, context)
                        cached = None if bypass_cache else AnswerCache.objects.filter(owner=user, cache_key=key).first()
                        if (cached and sources_allowed(user, cached.sources)
                                and [(x.get('document_id'), x.get('chunk_id')) for x in cached.sources]
                                    == [(x['document_id'], x['chunk_id']) for x in sources]):
                            # Verify policy again before delivering an OpenAI-derived cached answer.
                            check = routing.authorize_cloud(user, configured, cloud_consent, question, context,
                                                            selected, sources, acl_at_start)
                            if not check.allowed or check.signature() != route.signature():
                                raise PermissionDenied('Polityka chmurowa uległa zmianie. Ponów pytanie.')
                            result = cached.answer
                            diagnostics['cache_hit'] = True
                            route_info.update(actual_provider='cache', actual_model='', answer_from_cache=True,
                                reason='Odpowiedź OpenAI z cache; nie wysłano nowego zapytania do API.')
                            cache_write = True
                        else:
                            result, metadata = routing.openai_answer(user, configured, route, cloud_consent,
                                question, context, selected, sources, acl_at_start)
                            if evaluation:
                                diagnostics['first_cloud'] = result
                                diagnostics['first_incomplete'] = bool(metadata.get('incomplete'))
                            result = clean_answer(result) if advanced else result
                            route_info['api_calls'].append(metadata)
                            issues = answer_warnings(question, result, selected, sources)
                            if metadata.get('incomplete'):
                                issues.append('niekompletna odpowiedź API')
                            route_info['answer_call'] = 1
                            if issues and route.retry:
                                route_info['retry_attempted'] = True
                                if detailed:
                                    diagnostics['cloud_retry_system'], _ = routing.cloud_prompts(question, context, retry=True)
                                try:
                                    retry, retry_meta = routing.openai_answer(user, configured, route, cloud_consent,
                                        question, context, selected, sources, acl_at_start, retry=True)
                                    retry = clean_answer(retry) if advanced else retry
                                    route_info['api_calls'].append(retry_meta)
                                    retry_issues = answer_warnings(question, retry, selected, sources)
                                    if retry_meta.get('incomplete'):
                                        retry_issues.append('niekompletna odpowiedź API')
                                    # Never replace a complete response with an API-truncated one.
                                    if len(retry_issues) < len(issues) and not retry_meta.get('incomplete'):
                                        result, metadata, issues = retry, retry_meta, retry_issues
                                        route_info['answer_call'] = 2
                                        route_info['retry_used'] = True
                                except (PermissionDenied, routing.ai.AIProviderError):
                                    route_info['retry_failed'] = True
                            actual_model = metadata.get('model', '')
                            diagnostics['model'] = ('openai:' + actual_model)[:150] if actual_model else ('openai:'+route.model)[:150]
                            route_info.update(actual_provider='openai', actual_model=actual_model,
                                              answer_incomplete=bool(metadata.get('incomplete')),
                                              quality_issues=issues)
                            # Do not retain potentially incomplete/unreferenced cloud answers in the answer cache.
                            cache_write = not bypass_cache and not issues and not metadata.get('incomplete')
                    else:
                        # No implicit cloud escalation or cross-provider cache fallback.
                        if scope_token(user) != acl_at_start or not sources_allowed(user, sources):
                            raise PermissionDenied('Uprawnienia do dokumentów uległy zmianie.')
                        if (advanced and grounded_enabled()
                                and diagnostics['intent'] in ('FACT', 'IDENTIFIER', 'LIST')):
                            from .grounded41932 import local_scope
                            with local_scope([c.text for _, _, c, _ in selected], diagnostics):
                                result = answer(question, context)
                        else:
                            result = answer(question, context) or 'Model nie zwrócił odpowiedzi.'
                        route_info.update(actual_provider='ollama', actual_model=llm_identifier())
                        if advanced:
                            result = clean_answer(result)
                        if diagnostics.get('grounded'):
                            if diagnostics['grounded']['mode'] == 'abstain':
                                cache_write = False
                        elif citation_only(result):
                            if scope_token(user) != acl_at_start or not sources_allowed(user, sources):
                                raise PermissionDenied('Uprawnienia do dokumentów uległy zmianie.')
                            diagnostics['citation_retry'] = result
                            retry_question = question + (
                                '\nPopraw format. Podaj konkretną informację z tekstu źródła, '
                                'następnie numer tego źródła w nawiasach kwadratowych. '
                                'Jeśli brak informacji, powiedz to wprost.')
                            try:
                                retry = clean_answer(answer(retry_question, context) or '')
                            except routing.ai.AIProviderError:
                                retry = ''
                            refs = re.findall(r'\[(\d{1,8})\]', retry)
                            if (re.search(r'\w', re.sub(r'\[\d+\]', '', retry)) and refs
                                    and all(1 <= int(n) <= len(sources) for n in refs)):
                                result = retry
                                diagnostics['citation_retry_used'] = True
                            else:
                                result = 'Model zwrócił sam przypis. Ponowienie nie dostarczyło odpowiedzi z poprawnym numerem źródła.'
                                diagnostics['citation_retry_failed'] = True
                                cache_write = False
                        elif advanced:
                            missing = procedure_missing(question, result, selected)
                            if missing and llm_provider() == 'ollama' and getattr(settings, 'RAG_ADVANCED_RETRY', False):
                                if scope_token(user) != acl_at_start or not sources_allowed(user, sources):
                                    raise PermissionDenied('Uprawnienia do dokumentów uległy zmianie.')
                                retry_question = question + '\nPodaj wszystkie istotne kroki procedury na podstawie źródeł. Nie powtarzaj pytania.'
                                diagnostics['advanced_retry_attempted'] = True
                                try:
                                    retry = clean_answer(answer(retry_question, context) or '')
                                except Exception:
                                    retry = ''
                                    diagnostics['advanced_retry_failed'] = True
                                if retry and len(procedure_missing(question, retry, selected)) < len(missing):
                                    result = retry
                                    diagnostics['advanced_retry_used'] = True
                                if detailed:
                                    diagnostics['retry_question'] = retry_question
            diagnostics['generation_ms'] = 0 if diagnostics['cache_hit'] else round(timing.measurements_ms['generation'])
            diagnostics['usage'] = ({'from_cache': True, 'calls': 0, 'cost_usd': '0'}
                                    if diagnostics['cache_hit'] else summarize_calls(usage_calls))
            if usage_calls:
                try:
                    persist_calls(_usage_db_path(), user.pk, key, usage_calls)
                except Exception:
                    diagnostics['usage_storage_error'] = True

    quality_start = time.perf_counter()
    diagnostics['quality'] = evaluate_answer(question, result, sources, selected, docs)
    if advanced:
        missing = procedure_missing(question, result, selected)
        if missing:
            diagnostics['quality']['status'] = 'warning'
            diagnostics['quality']['warnings'].append('Możliwe pominięte elementy procedury: ' + ', '.join(missing) + '. Kontrola heurystyczna.')
    additional = priority_sla_missing(question, result, selected)
    if additional:
        diagnostics['quality']['status'] = 'warning'
        diagnostics['quality']['warnings'].append('Możliwe pominięte dane: ' + ', '.join(additional) + '. Weryfikacja heurystyczna.')
    if diagnostics.get('grounded', {}).get('mode') in ('quote', 'repair'):
        diagnostics['quality']['warnings'].append(diagnostics['grounded']['label'] + '. Sprawdź treść źródła.')
    if diagnostics.get('citation_retry_failed'):
        diagnostics['quality']['status'] = 'warning'
        diagnostics['quality']['warnings'].append(result)
    if route_info.get('answer_incomplete'):
        diagnostics['quality']['status'] = 'warning'
        diagnostics['quality']['warnings'].append('API zgłosiło niekompletną odpowiedź. Sprawdź limit tokenów i źródła.')
    if route_info.get('retry_failed'):
        diagnostics['quality']['warnings'].append('Nie udało się wykonać dozwolonego ponowienia OpenAI; zachowano pierwszą odpowiedź.')
        diagnostics['quality']['status'] = 'warning'
    diagnostics['quality_ms'] = round((time.perf_counter() - quality_start) * 1000, 2)
    diagnostics['total_ms'] = round((time.perf_counter() - start) * 1000)
    diagnostics.setdefault('usage', summarize_calls([]))
    diagnostics['usage_totals'] = _safe_usage_totals(user.pk)
    _add_stage_diagnostics(diagnostics, timing)

    # A cached result and a fresh response keep the same document scope.
    if scope_token(user) != acl_at_start or not sources_allowed(user, sources):
        raise PermissionError('Uprawnienia do dokumentów uległy zmianie.')
    if detailed and not sources_allowed(user, trace.get('candidates', [])):
        raise PermissionError('Uprawnienia do dokumentów diagnostycznych uległy zmianie.')
    diagnostics['_acl_scope'] = acl_at_start
    if evaluation:
        timing.log()
        return result, sources, diagnostics
    if sources and selected and cache_write and not diagnostics['cache_hit']:
        AnswerCache.objects.update_or_create(
            owner=user, cache_key=key,
            defaults={'answer': result, 'sources': sources},
        )
    entry, created = _save_query(user, question, result, sources, diagnostics,
                        request_key=key if cache_write else None, document_id=document_id)
    diagnostics['query_id'] = entry.pk
    diagnostics['duplicate'] = not created
    timing.log()
    return result, sources, diagnostics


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

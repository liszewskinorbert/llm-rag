"""CPU-friendly hybrid ranking for small Django RAG installations (v4.14).

No dependency on Django or a second inference model. Inputs are Chunk-like
objects with .text, .vector, .position, .document and .document_id.
"""
import math
import re
import unicodedata
from collections import Counter

from .radeon import max_cosines

RANKING_VERSION = 'v4.14.4-adaptive-context-1'


def tokenize(text):
    text = unicodedata.normalize('NFKC', str(text)).casefold()
    return re.findall(r'[^\W_]+(?:[-./][^\W_]+)*', text, flags=re.UNICODE)


def _plain(text):
    """Normalize Polish spelling for robust intent detection."""
    raw = unicodedata.normalize('NFKD', str(text)).casefold().replace('ł', 'l')
    return ''.join(ch for ch in raw if not unicodedata.combining(ch))


def _plain_tokens(text):
    return tokenize(_plain(text))


def _scope(query):
    """Cheap deterministic question scope classifier, with no AI request."""
    q = ' '.join(_plain_tokens(query))
    comparison = bool(re.search(r'\b(porownaj|porownanie|zestaw|roznice|podobienstwa)\b', q))
    broad = any(t in q for t in (
        'wszystkie informacje', 'wszystkich informacji', 'pelna historie',
        'pelne zestawienie', 'cale cv', 'caly dokument', 'zbiorcze podsumowanie',
        'zbiorcze informacje', 'kompletne podsumowanie', 'podsumowanie informacji',
        'wszystkie stanowiska', 'wszystkie okresy',
    ))
    # Multi-facet summary: education, employment and competences together.
    topics = sum(any(x in q for x in stems) for stems in (
        ('wyksztalc', 'edukac', 'studi'),
        ('zatrudn', 'pracow', 'doswiadcz', 'stanowisk'),
        ('umiejetn', 'kompetenc', 'kwalifikac'),
    ))
    broad = broad or (topics >= 2 and any(x in q for x in ('podsum', 'wszystk', 'zestaw')))
    detail = any(x in q for x in ('wymien', 'podaj', 'opisz', 'lista', 'historie', 'zestaw'))
    return 'comparison' if comparison else 'broad' if broad else 'detailed' if detail else 'simple'


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / den if den else 0.0


def lexical_score(query, text):
    q, t = Counter(tokenize(query)), Counter(tokenize(text))
    return sum(min(v, t[k]) for k, v in q.items()) / sum(q.values()) if q else 0.0


def _text(chunk):
    """Index chunk content and its heading, NOT the filename.

    Attaching filenames to every chunk artificially makes all chunks of a
    person-specific document appear to match the person's full name.
    """
    return ' '.join(filter(None, (getattr(chunk, 'text', ''),
                                    getattr(chunk, 'section_title', ''))))


def _filename(chunk):
    return getattr(getattr(chunk, 'document', None), 'filename', '')


def _person_overview(question):
    """Detect narrow biography requests, not broad information requests."""
    q = ' '.join(_plain_tokens(question))
    return bool(re.match(r'^(kim jest|kim byl|kim byla|kto to jest)\b', q))

def _identifies_person(chunk, question):
    """The evidence chunk itself must contain a named subject + profile."""
    tokens = _plain_tokens(question)
    names = [t for t in tokens if t not in {'kim', 'jest', 'byl', 'byla', 'kto', 'to'}]
    if len(names) < 2:
        return False
    words = set(_plain_tokens(_text(chunk)))
    if not all(name in words for name in names):
        return False
    body = _plain(_text(chunk))
    return any(s in body for s in ('profil zawodowy', 'osoba:', 'zyciorys zawodowy',
                                    'biografia', 'o mnie', 'doswiadczenie zawodowe'))

# Filename-derived subjects are only used when a question names an individual.
# Generic HR and HelpDesk documents never qualify as a person-specific CV.
_SUBJECT_NOISE = {'cv', 'rag', 'uporzadkowany', 'uporzadkowana', 'resume',
                  'zyciorys', 'profil', 'final', 'nowy', 'wersja'}


def _same_name_form(a, b):
    """Lightweight Polish inflection handling: Edyty/Edyta, Anny/Anna.

    This is NOT a linguistic NER model. Two first+last name tokens must match
    to avoid filtering documents on one common word.
    """
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    return a[:min(4, len(a)-1)] == b[:min(4, len(b)-1)]


def _subject_tokens(chunk):
    filename = _filename(chunk)
    stem = filename.rsplit('.', 1)[0]
    parts = [t for t in tokenize(stem) if t not in _SUBJECT_NOISE]
    # File naming convention: CV_First_Last[_additional_metadata].txt
    # Require explicit CV prefix and two name tokens.
    if not tokenize(stem) or tokenize(stem)[0] != 'cv' or len(parts) < 2:
        return ()
    return tuple(parts[:2])


def _named_documents(query, chunks):
    q = tokenize(query)
    subjects = {}
    for i, chunk in enumerate(chunks):
        subject = _subject_tokens(chunk)
        if subject and all(any(_same_name_form(part, token) for token in q)
                           for part in subject):
            subjects.setdefault(chunk.document_id, []).append(i)
    return subjects


def _topic(query):
    q = set(_plain_tokens(query))
    if q & {'wyksztalcenie', 'edukacja', 'studia', 'ukonczyla', 'ukonczyl'}:
        return 'education'
    if q & {'doswiadczenie', 'zatrudnienie', 'pracowala', 'pracowal', 'stanowiska'}:
        return 'employment'
    return None


def _topic_strength(chunk, topic):
    if not topic:
        return 0.0
    body = _plain(_text(chunk))
    if topic == 'education':
        headings = ('wyksztalcenie', 'edukacja', 'studia')
        details = ('magister', 'licencjat', 'liceum', 'uczelnia', 'uniwersytet', 'szkola')
    else:
        headings = ('doswiadczenie zawodowe', 'historia zatrudnienia')
        details = ('pracodawca:', 'stanowisko:', 'okres:', 'obowiazki:')
    if any(h in body for h in headings):
        return 1.0
    if sum(t in body for t in details) >= 2:
        return 0.55
    return 0.0


def _focused_short_question(query, topic):
    """Only use single-source short-circuit for narrow questions, not lists."""
    q = ' '.join(_plain_tokens(query))
    broad = ('porownaj', 'wymien', 'wszystkie', 'opisz szczegolowo', 'porownanie', 'zestaw')
    return bool(topic == 'education' and not any(w in q for w in broad)
                and (q.startswith('jakie wyksztalcenie') or
                     q.startswith('jaka szkole')))

def bm25_scores(query, chunks, k1=1.5, b=0.75):
    if not chunks:
        return []
    q = set(tokenize(query))
    tokenized = [tokenize(_text(c)) for c in chunks]
    return _bm25(q, tokenized, k1, b)


def _bm25(q, tokenized, k1=1.5, b=0.75):
    lengths = [len(t) for t in tokenized]
    average = max(1.0, sum(lengths) / len(tokenized))
    counts = [Counter(words) for words in tokenized]
    df = Counter(term for words in counts for term in words)
    n = len(tokenized)
    scores = []
    for freq, length in zip(counts, lengths):
        score = 0.0
        for term in q:
            if not freq[term]:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            tf = freq[term]
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / average))
        scores.append(score)
    return scores


def morphology_scores(query, chunks, transform):
    # Score a lemma only if another surface form actually occurs. Count exact
    # forms for document frequency too, so rare variants do not inflate IDF.
    forms = set(tokenize(query))
    keys = {key for word in forms if (key := transform(word))}
    if not keys or not chunks:
        return [0.0]*len(chunks)
    docs, shared = [], set()
    for chunk in chunks:
        mapped = []
        for word in tokenize(_text(chunk)):
            key = transform(word)
            if key in keys and word not in forms:
                shared.add(key)
            mapped.append(key)
        docs.append(mapped)
    return _bm25(shared, docs) if shared else [0.0]*len(chunks)


def identifiers(text):
    """Detect technical identifiers (E133, XR-120, A1/B2, 192.168.1.1).

    Do not regard names or arbitrary common words as technical identifiers.
    """
    raw = re.findall(r'(?<!\w)[\w]+(?:[-./][\w]+)*(?!\w)',
                     unicodedata.normalize('NFKC', text), flags=re.UNICODE)
    result = set()
    for token in raw:
        if len(token) < 2 or not any(c.isdigit() for c in token):
            continue
        if len(token) > 48:
            continue
        # Exclude a plain standalone number (often a date/page index), but
        # retain alphanumeric codes and dotted IP-like addresses.
        if token.isdigit():
            continue
        result.add(token.casefold())
    return result


def _rrf(indices, n, k=60):
    result = [0.0] * n
    for order in indices:
        for rank, ix in enumerate(order, 1):
            result[ix] += 1.0 / (k + rank)
    return result


def _redundancy(candidate, selected):
    """Token Jaccard, intentionally not requiring additional embeddings."""
    a = set(tokenize(candidate.text))
    if not a or not selected:
        return 0.0
    return max((len(a & (b := set(tokenize(c.text)))) / max(1, len(a | b)))
               for c in selected)


def rank_chunks(query, query_vector, chunks, top_k=3, candidate_limit=20,
                min_similarity=0.35, *, min_sources=1,
                relative_cutoff=0.50, context_char_budget=6500,
                advanced=False, trace=None, variant_vectors=(), lemma=None, metrics=None):
    """Return [(cosine, lexical, chunk, detail), ...] in evidence order.

    Candidate pooling is the union of cosine, BM25 and exact-id leaders;
    exact-id matches may bypass the semantic floor. A coverage/diversity
    rerank then dynamically chooses between min_sources and top_k sources.
    """
    if not chunks or top_k <= 0 or candidate_limit <= 0:
        return []
    from .advanced_rag import plan, evidence, coverage
    query_plan = plan(query) if advanced else {'intent': 'legacy', 'variants': [query]}
    if trace is not None:
        trace.update(query_plan)
        trace['candidates'] = []
    n = len(chunks)
    named_docs = _named_documents(query, chunks)
    scope = _scope(query)
    # With a specific name, exclude unrelated HR/HelpDesk snippets; preserve
    # all matched CVs for comparisons (never limit to the first person).
    focused_docs = set(named_docs) if named_docs else set()
    topic = _topic(query)
    vectors = [c.vector for c in chunks]
    cos = max_cosines([query_vector], vectors, cosine, trace=metrics)
    variant_cos = max_cosines(variant_vectors, vectors, cosine) if advanced and variant_vectors else [0.0]*n
    semantic = [max(a, .92*b) for a,b in zip(cos, variant_cos)] if advanced and variant_vectors else cos
    lex = [lexical_score(query, _text(c)) for c in chunks]
    bm25 = bm25_scores(query, chunks)
    if advanced and len(query_plan['variants']) > 1:
        expanded = bm25_scores(query_plan['variants'][1], chunks)
        # Original lexical relevance remains; expansion is only a secondary signal.
        bm25 = [a + 0.35*b for a,b in zip(bm25, expanded)]
    morph = morphology_scores(query, chunks, lemma) if lemma and not focused_docs else [0.0]*n
    if lemma:
        bm25 = [a + .35*m for a,m in zip(bm25,morph)]
    # Filenames are a weak document-level hint, not content for each chunk.
    filename_match = [lexical_score(query, _filename(c)) for c in chunks]
    q_ids = identifiers(query)
    matched_ids = [q_ids & identifiers(_text(c)) for c in chunks]
    exact = [bool(s) for s in matched_ids]
    qualified = [i for i in range(n) if (semantic[i] >= min_similarity or lex[i] > 0 or exact[i]
                      or (morph[i] > 0 and not q_ids))
                 and (not focused_docs or chunks[i].document_id in focused_docs)]
    # Topic-bearing sections are eligible even if their embedding similarity
    # falls below the usual threshold. This does not bypass owner filtering,
    # which the caller performs before this function.
    if focused_docs and topic:
        qualified = sorted(set(qualified) | {
            i for i in range(n)
            if chunks[i].document_id in focused_docs and _topic_strength(chunks[i], topic) >= .9
        })
    # A specific requested code must not be answered from a conflicting code
    # simply because its semantic vector is similar. If exact evidence exists,
    # require all requested technical identifiers in the candidate passage.
    if q_ids and any(q_ids.issubset(matched_ids[i]) for i in qualified):
        qualified = [i for i in qualified if q_ids.issubset(matched_ids[i])]
    if not qualified:
        return []
    sem_order = sorted(qualified, key=lambda i: (-semantic[i], i))
    bm_order = sorted(qualified, key=lambda i: (-bm25[i], i))
    rrf = _rrf([sem_order, bm_order], n)
    max_bm = max((bm25[i] for i in qualified), default=0) or 1
    # Scale each component within its own valid range. Identifiers get a
    # strong boost only for exact (not fuzzy) matches.
    score = {}
    for i in qualified:
        bm_norm = bm25[i] / max_bm
        score[i] = (0.32 * max(0.0, semantic[i]) + 0.20 * bm_norm +
                    0.17 * lex[i] + 0.16 * (rrf[i] / (2 / 61)) +
                    0.15 * (len(matched_ids[i]) / len(q_ids) if q_ids else 0.0) +
                    0.02 * filename_match[i] +
                    (0.55 * _topic_strength(chunks[i], topic)
                     if focused_docs and topic else 0.0))
    # Broad requests need coverage, not just the highest five scores.
    # Expansion is restricted to explicitly named CV(s). Global questions keep
    # the original relevance qualification, avoiding unrelated documents.
    if scope == 'broad' and focused_docs and not q_ids:
        qualified = sorted(set(qualified) | {
            i for i in range(n) if chunks[i].document_id in focused_docs
        })
        for i in qualified:
            if i not in score:
                score[i] = 0.02 * filename_match[i] + 0.08 * max(0, cos[i])
    base_score = dict(score)
    boosts = {i: evidence(query_plan, _text(chunks[i])) if advanced and semantic[i] >= min_similarity else 0.0 for i in qualified}
    inflection = {i: coverage(query_plan.get('content_terms', []), _text(chunks[i]))
                  if advanced and not focused_docs and not q_ids and scope == 'simple' else 0.0 for i in qualified}
    for i in qualified:
        score[i] += 0.38 * boosts[i] + 0.12 * inflection[i]
    if trace is not None and trace.get('full_ranking'):
        trace['candidates'] = [
            dict(document_id=chunks[i].document_id, chunk_id=chunks[i].pk)
            for i in sorted(qualified, key=lambda i: (-score[i], i))
        ]
    elif trace is not None:
        trace['candidates'] = [dict(chunk_id=getattr(chunks[i], 'pk', None),
            document_id=chunks[i].document_id, section=getattr(chunks[i], 'section_title', ''),
            cosine=round(cos[i], 4), variant_cosine=round(variant_cos[i],4), bm25=round(bm25[i],4), morph_bm25=round(morph[i],4), base=round(base_score[i],4),
            coverage=round(inflection[i],4),
            intent_score=round(boosts[i],4), final=round(score[i],4))
            for i in sorted(qualified,key=lambda i:(-score[i],i))[:min(50,max(candidate_limit,top_k))]]
    adaptive_cap = {'simple': 3, 'detailed': 6, 'broad': 12, 'comparison': 12}[scope]
    if scope in ('broad', 'comparison'):
        context_char_budget = max(context_char_budget, 12000)
    # top_k remains the caller's baseline, but broad queries may exceed it.
    # Never exceed the 12-chunk safety bound, candidate pool or char budget.
    top_k = min(12, max(top_k, adaptive_cap if scope != 'simple' else 1))
    # For ordinary simple questions keep previous behavior and evidence floor.
    preselect = sorted(qualified, key=lambda i: (-score[i], i))[:max(candidate_limit, top_k)]
    max_score = max(score[i] for i in preselect)
    # For narrowly scoped individual procedures, avoid competing passages about
    # collective incidents or single objects when strong direct evidence exists.
    if advanced and scope == 'simple' and query_plan['intent'] == 'individual_procedure' and not q_ids and query_plan.get('anchors') and boosts[preselect[0]] >= .72:
        direct = [i for i in preselect if boosts[i] >= .72]
        if direct:
            preselect = direct
            top_k = min(top_k, 2)
    if (len(focused_docs) == 1 and _focused_short_question(query, topic)
            and preselect and _topic_strength(chunks[preselect[0]], topic) >= .9):
        top_k = 1
    if _person_overview(query):
        leading = preselect[0]
        if _identifies_person(chunks[leading], query):
            top_k = min(top_k, 1)
    chosen = []
    budget = 0
    # When a question explicitly references multiple CVs, reserve one strong
    # result from each so a high-scoring CV cannot monopolize the context.
    if len(focused_docs) > 1:
        per_doc = []
        for doc_id in focused_docs:
            entries = [i for i in preselect if chunks[i].document_id == doc_id]
            if entries:
                per_doc.append(max(entries, key=lambda i: (score[i], -i)))
        if len(per_doc) <= top_k:
            for i in sorted(per_doc, key=lambda i: (-score[i], i)):
                chosen.append(i)
                preselect.remove(i)
                budget += len(chunks[i].text)
    # Include evidence-rich extra passages only when their relevance warrants
    # it; a default relative floor of 0.50 avoids unrelated second chunks
    # while callers can lower it for explicitly broad multi-part questions.
    while preselect and len(chosen) < top_k:
        def adjusted(i):
            penalty = _redundancy(chunks[i], [chunks[j] for j in chosen])
            # Keep relevant adjacent chunks, but penalize near duplicates.
            return score[i] - 0.19 * max(0.0, penalty - 0.55)
        idx = max(preselect, key=lambda i: (adjusted(i), -i))
        preselect.remove(idx)
        if chosen and score[idx] < max_score * relative_cutoff:
            if not (scope == 'broad' and focused_docs
                    and chunks[idx].document_id in focused_docs):
                break
        if chosen and _redundancy(chunks[idx], [chunks[j] for j in chosen]) > 0.92:
            continue
        length = len(chunks[idx].text)
        if chosen and budget + length > context_char_budget:
            continue
        chosen.append(idx)
        budget += length
    # When a relevant chunk exists, always return at least the best one.
    if not chosen:
        chosen = [max(qualified, key=lambda i: (score[i], -i))]
    # min_sources cannot override an evidence quality floor; extra weak
    # chunks would be misleading and waste tokens.
    return [(cos[i], lex[i], chunks[i], {
        'bm25': round(bm25[i], 4),
        'morph_bm25': round(morph[i], 4),
        'intent_score': round(boosts[i], 4),
        'coverage': round(inflection[i], 4),
        'variant_cosine': round(variant_cos[i], 4),
        'base_score': round(base_score[i], 4),
        'ranking_score': round(score[i], 4),
        'exact_identifier': exact[i],
        'matched_identifiers': sorted(matched_ids[i]),
    }) for i in chosen]

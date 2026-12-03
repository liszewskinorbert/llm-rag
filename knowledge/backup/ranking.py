"""CPU-friendly hybrid ranking for small Django RAG installations (v4.14).

No dependency on Django or a second inference model. Inputs are Chunk-like
objects with .text, .vector, .position, .document and .document_id.
"""
import math
import re
import unicodedata
from collections import Counter

RANKING_VERSION = 'v4.14.1-hybrid-bm25-identifiers-mmr-dynamic-2'


def tokenize(text):
    text = unicodedata.normalize('NFKC', str(text)).casefold()
    return re.findall(r'[^\W_]+(?:[-./][^\W_]+)*', text, flags=re.UNICODE)


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / den if den else 0.0


def lexical_score(query, text):
    q, t = Counter(tokenize(query)), Counter(tokenize(text))
    return sum(min(v, t[k]) for k, v in q.items()) / sum(q.values()) if q else 0.0


def _text(chunk):
    return ' '.join(filter(None, (getattr(chunk, 'text', ''),
        getattr(chunk, 'section_title', ''),
        getattr(getattr(chunk, 'document', None), 'filename', ''))))


def bm25_scores(query, chunks, k1=1.5, b=0.75):
    if not chunks:
        return []
    q = set(tokenize(query))
    tokenized = [tokenize(_text(c)) for c in chunks]
    lengths = [len(t) for t in tokenized]
    average = max(1.0, sum(lengths) / len(chunks))
    counts = [Counter(words) for words in tokenized]
    df = Counter(term for words in counts for term in words)
    n = len(chunks)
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
                relative_cutoff=0.50, context_char_budget=6500):
    """Return [(cosine, lexical, chunk, detail), ...] in evidence order.

    Candidate pooling is the union of cosine, BM25 and exact-id leaders;
    exact-id matches may bypass the semantic floor. A coverage/diversity
    rerank then dynamically chooses between min_sources and top_k sources.
    """
    if not chunks or top_k <= 0 or candidate_limit <= 0:
        return []
    n = len(chunks)
    cos = [cosine(query_vector, c.vector) for c in chunks]
    lex = [lexical_score(query, _text(c)) for c in chunks]
    bm25 = bm25_scores(query, chunks)
    q_ids = identifiers(query)
    matched_ids = [q_ids & identifiers(_text(c)) for c in chunks]
    exact = [bool(s) for s in matched_ids]
    qualified = [i for i in range(n) if cos[i] >= min_similarity or lex[i] > 0 or exact[i]]
    # A specific requested code must not be answered from a conflicting code
    # simply because its semantic vector is similar. If exact evidence exists,
    # require all requested technical identifiers in the candidate passage.
    if q_ids and any(q_ids.issubset(matched_ids[i]) for i in qualified):
        qualified = [i for i in qualified if q_ids.issubset(matched_ids[i])]
    if not qualified:
        return []
    sem_order = sorted(qualified, key=lambda i: (-cos[i], i))
    bm_order = sorted(qualified, key=lambda i: (-bm25[i], i))
    rrf = _rrf([sem_order, bm_order], n)
    max_bm = max((bm25[i] for i in qualified), default=0) or 1
    # Scale each component within its own valid range. Identifiers get a
    # strong boost only for exact (not fuzzy) matches.
    score = {}
    for i in qualified:
        bm_norm = bm25[i] / max_bm
        score[i] = (0.32 * max(0.0, cos[i]) + 0.20 * bm_norm +
                    0.17 * lex[i] + 0.16 * (rrf[i] / (2 / 61)) +
                    0.15 * (len(matched_ids[i]) / len(q_ids) if q_ids else 0.0))
    preselect = sorted(qualified, key=lambda i: (-score[i], i))[:candidate_limit]
    max_score = max(score[i] for i in preselect)
    chosen = []
    budget = 0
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
        'ranking_score': round(score[i], 4),
        'exact_identifier': exact[i],
        'matched_identifiers': sorted(matched_ids[i]),
    }) for i in chosen]

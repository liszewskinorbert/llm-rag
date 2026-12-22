"""BM25 on authorized text only. Never fetches vector columns or invokes a provider."""

import hashlib
import heapq
import math
import re
from collections import Counter, OrderedDict
from functools import lru_cache
from threading import RLock

from django.core.exceptions import PermissionDenied

from . import morphology
from .advanced_rag import plain
from .department_acl import department_filter, scope_token
from .models import Chunk

TOKEN = re.compile(r"[^\W_]+(?:(?:[-./_‐‑‒–—−]|(?<=\d):(?=\d))[^\W_]+)*", re.UNICODE)
PUNCTUATION = str.maketrans({**{mark: "-" for mark in "_‐‑‒–—−"}, ":": "."})
NOISE = frozenset(
    "a albo ale co czy dla do gdzie gdy i ile jak jakie jaki jaka jest kiedy kto lub na o od oraz po przy sa sie to w z za ze".split()
)
MAX_RESULTS = 20


@lru_cache(maxsize=16384)
def _keys(word, lemma):
    folded = word.casefold().translate(PUNCTUATION)
    base = lemma(folded) if lemma else None
    if base:
        return (plain(folded), "~" + plain(base))
    return (plain(folded),)


class _TermCounts:
    """Bounded process-local cache of word counts, separate from permissions and search results.

    Never skip the authorized database query. The key covers the actual text and the
    morphology function so edits, re-indexing and dictionary switches are immediate.
    """

    def __init__(self, budget=160_000):
        self.budget = budget
        self.entries = OrderedDict()
        self.lock = RLock()
        self.size = 0

    def get(self, text, lemma):
        key = (hashlib.sha256(text.encode()).digest(), lemma)
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
        words = Counter(TOKEN.findall(text))
        counts = tuple((_keys(word, lemma), hits) for word, hits in words.items())
        if len(text) > 6000 or not counts:
            return counts
        with self.lock:
            if key not in self.entries:
                self.entries[key] = counts
                self.size += len(counts)
                while self.size > self.budget or len(self.entries) > 4096:
                    _, evicted = self.entries.popitem(last=False)
                    self.size -= len(evicted)
        return counts


_term_counts = _TermCounts()


def _frequencies(text, terms, lemma):
    freq = Counter()
    for keys, hits in _term_counts.get(text, lemma):
        for key in keys:
            if key in terms:
                freq[key] += hits
                break
    return freq


def _matches(text, terms, lemma):
    for match in TOKEN.finditer(text):
        for key in _keys(match.group(), lemma):
            if key in terms:
                yield match, key
                break


def _highlight(text, terms, lemma):
    """Return pairs of plain strings and flags. The template escapes every fragment."""
    start = 0
    for match, _ in _matches(text, terms, lemma):
        yield text[start : match.start()], False
        yield match.group(), True
        start = match.end()
    yield text[start:], False


def search_text(user, question, *, document_id=None):
    lemma = morphology.state()[0]
    words = [word for word in TOKEN.findall(question) if plain(word) not in NOISE]
    if not words:
        return []
    terms = {key for word in words for key in _keys(word, lemma)}
    # Require requested codes, not just common words from another instruction.
    codes = {_keys(w, lemma)[0] for w in words if any(c.isdigit() for c in w) and not w.isdecimal()}
    scope = scope_token(user)

    def authorized():
        chunks = Chunk.objects.filter(department_filter(user, "document__"), document__status="ready")
        return chunks if document_id is None else chunks.filter(document_id=document_id)

    candidates, df = [], Counter()
    count = total_length = 0
    # Keep only sparse counts, not the corpus, for scoring. Fetch the winners again under ACL.
    rows = authorized().values_list("pk", "document__index_revision", "text", "section_title")
    for pk, revision, text, title in rows.iterator(chunk_size=250):
        body = title + "\n" + text
        length = len(body)
        total_length += length
        count += 1
        freq = _frequencies(body, terms, lemma)
        if freq and codes.issubset(freq):
            df.update(freq.keys())
            candidates.append((pk, revision, length, freq))
    if not candidates:
        return []
    average = max(1, total_length / count)

    def score(row):
        pk, _, length, freq = row
        norm = 1.5 * (0.25 + 0.75 * length / average)
        value = sum(
            math.log(1 + (count - df[key] + 0.5) / (df[key] + 0.5))
            * (2.5 * hits)
            / (hits + norm)
            * (0.55 if key.startswith("~") else 1)
            for key, hits in freq.items()
        )
        return value, -pk

    best = heapq.nlargest(MAX_RESULTS, candidates, key=score)
    winners = (
        authorized()
        .select_related("document")
        .only(
            "text",
            "section_title",
            "page_number",
            "position",
            "document__filename",
            "document__index_revision",
            "document__department__name",
        )
        .select_related("document__department")
        .in_bulk([row[0] for row in best])
    )
    if scope_token(user) != scope:
        raise PermissionDenied("Uprawnienia do dokumentów uległy zmianie.")
    results = []
    for pk, revision, _, _ in best:
        chunk = winners.get(pk)
        if chunk and chunk.document.index_revision == revision:
            results.append({"chunk": chunk, "parts": list(_highlight(chunk.text, terms, lemma))})
    return results

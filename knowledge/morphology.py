"""Lokalny, opcjonalny kanał lematów dla polskiego BM25."""
import logging
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from importlib.metadata import version
from threading import RLock

_lock = RLock()
_override = ContextVar('morfeusz_switch', default=None)
_word = re.compile(r'[a-ząćęłńóśźż]{4,48}')
_skip = set('który jaki jaka jakie kiedy gdzie czyj ile dlaczego być mieć zostać móc musieć ten taka taki sam tylko można powinien'.split())


@contextmanager
def mode(value):
    token = _override.set(value)
    try:
        yield
    finally:
        _override.reset(token)


@lru_cache(maxsize=1)
def _load():
    try:
        import morfeusz2
        engine = morfeusz2.Morfeusz()
        dictionary = engine.dict_id
        if callable(dictionary):
            dictionary = dictionary()
        return engine, f"Morfeusz 2 · {version('morfeusz2')} · {dictionary} · BM25+0.35"
    except (ImportError, OSError, RuntimeError, AttributeError) as exc:
        logging.getLogger(__name__).info('Morfeusz 2 niedostępny (%s)',type(exc).__name__)
        return None, 'wyłączony · brak działającej biblioteki'


def state():
    setting = _override.get() or os.getenv('RAG_MORFEUSZ2','auto')
    if setting.lower().strip() in {'0','off','false','no'}:
        return None, 'wyłączony'
    with _lock:
        engine, label = _load()
    return (lemma if engine is not None else None), label


@lru_cache(maxsize=32768)
def lemma(token):
    """Return one unambiguous lexical key or None. Leave technical strings alone."""
    if not _word.fullmatch(token):
        return None
    with _lock:
        engine, _ = _load()
        if engine is None:
            return None
        entries = engine.analyse(token)
    nouns, others = set(), set()
    for start, end, (form, base, tag, names, _) in entries:
        if start != 0 or end != 1 or form.casefold()!=token:
            continue
        pos = tag.split(':',1)[0]
        base = base.split(':',1)[0].casefold()
        if base in _skip or not _word.fullmatch(base):
            continue
        if pos == 'subst' and 'nazwa_pospolita' in names:
            nouns.add(base)
        elif pos in {'adj','ger','fin','inf','praet','imps','impt','ppas','pact'}:
            others.add(base)
    choices = nouns or others
    return next(iter(choices)) if len(choices)==1 else None

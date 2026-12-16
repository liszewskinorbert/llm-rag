"""Conservative relation matching over already authorized chunks. No test cases or labels."""
import re
from .advanced_rag import plain, words, term_match
from .grounded41932 import Fact, anchors, LEVEL, CODE, kind_of

COUNT = {'dwie':2, 'dwa':2, 'trzy':3, 'cztery':4, 'piec':5}
NUM = r'(?:\d+|dwa|dwie|trzy|cztery|piec)'


def relation(question):
    q = plain(question)
    match = re.search(r'\b(' + NUM + r')\s+(?:informacj\w*|dan\w*|pol\w*|element\w*)\b', q)
    if match and re.search(r'\b(?:zapis\w*|podac|wpis\w*|wymien\w*)', q):
        size = COUNT.get(match[1], int(match[1]) if match[1].isdigit() else 0)
        if 2 <= size <= 5:
            return 'list', size
    if re.search(r'\bkategori\w*',q) and re.search(r'wybr|wybier|wskaz',q):
        return 'category', 0
    if re.search(r'\b(?:do kogo|ktor\w* zespol\w*|do jakiego zespolu)\b',q):
        return 'recipient', 0
    if kind_of(question) == 'priority':
        return 'priority', 0
    return '', 0


def constraints(text):
    pairs = re.findall(r'\b(' + NUM + r')\s*(minut\w*|godzin\w*|osob\w*|uzytkown\w*)\b', plain(text))
    return {(str(COUNT.get(n,n)),unit[:4]) for n,unit in pairs}


def match_value(kind, size, sentence):
    if kind == 'list':
        m = re.search(r'(?i)\b(?:zapisz|podaj|wpisz|wymień)\s*:?\s+([^.;]+)', sentence)
        if m and not re.search(r'\bnie\s*$',plain(sentence[:m.start()])):
            parts = re.split(r',\s*|\s+(?:i|oraz)\s+', m[1])
            if len(parts) == size and all(0 < len(p.split()) <= 6 for p in parts):
                return m[1]
    elif kind == 'category':
        m = re.search(r'(?i)\b(?:wybierz|wskaż)\b[^.;]{0,55}?kategori\w*\s*[:=]?\s*[„"]([^”"]{2,85})[”"]', sentence)
        if m and not re.search(r'\bnie\b', plain(sentence[:m.end()])):
            return m[1]
    elif kind == 'recipient':
        m = re.search(r'(?i)\b(?:przekaż|przekazuje|przekazywane|skieruj|kieruje)\b[^.;]{0,60}?\bdo\s+(?:zespołu\s+)?([^,;.]{2,75})(?=[,;.]|$)', sentence)
        if m and not re.search(r'\bnie\s*$',plain(sentence[:m.start()])):
            return m[1]
    elif kind == 'priority':
        q = plain(sentence)
        levels = LEVEL.findall(sentence)
        if (len(levels)==1 and not re.search(r'\bnie\b',q)
                and re.search(r'\b(?:incydent\w*|priorytet\w*|oznacz\w*|zaklasyfik\w*|klasyfik\w*)\b[^.;]{0,48}\bp\d+\b', q)):
            return levels[0]
    return ''


def focus(question, chunks):
    kind,size = relation(question)
    if not kind:
        return []
    terms = anchors(question)
    requested = constraints(question)
    codes = {c for c in CODE.findall(question.upper()) if any(v.isdigit() for v in c)}
    found = []
    for idx, chunk in enumerate(chunks, 1):
        for m in re.finditer(r'[^.!?\n]+[.!?]?', chunk):
            sentence = m[0].strip()
            if not 5 <= len(sentence) <= 650 or re.search(r'\[\d+\]',sentence):
                continue
            value = match_value(kind,size,sentence)
            if not value or not codes.issubset(CODE.findall(sentence.upper())):
                continue
            if kind=='priority' and not requested.issubset(constraints(sentence)):
                continue
            tokens = set(words(sentence))
            nearby = set(words(chunk[max(0,m.start()-350):m.end()+140]))
            hits = sum(term_match(t,tokens) for t in terms)
            context_hits = sum(term_match(t,nearby) for t in terms)
            if hits < 2 or context_hits < min(3,len(terms)):
                continue
            if kind == 'priority' and not any(term_match(t,tokens) for t in terms if not t.startswith(('incydent','przypad','awari','oznacz','priorytet','zglosz'))):
                continue
            if kind == 'list' and context_hits < hits + 1 and hits < 3:
                continue
            if kind == 'category' and hits < 3 and context_hits < 4:
                continue
            if kind == 'recipient' and hits < 3:
                continue
            score = min(1., (hits + .5*(context_hits-hits))/max(1,len(terms)))
            if score >= .40:
                found.append(Fact(idx,sentence,score,value))
    return sorted(found,key=lambda f:-f.score)


def preserve(question, ranked, selected):
    """Keep matching chunks within the original cap. Never expand the authorized pool."""
    if len(ranked)<=len(selected) or not selected:
        return selected
    facts = focus(question, [item[2].text for item in ranked])
    keep = list(dict.fromkeys(f.source-1 for f in facts))
    if not keep:
        return selected
    order = keep + [i for i in range(len(ranked)) if i not in keep]
    return [ranked[i] for i in order[:len(selected)]]

"""Deterministic CPU reranking. No external model calls, no ACL decisions."""
import re
import unicodedata

VERSION = 'v4.18-cpu-intent-1'

def plain(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value.casefold().replace('ł','l')) if not unicodedata.combining(c))

# Generic Polish intent patterns; no document IDs or answer text hardcoded.
INDIVIDUAL = r'\b(?:pojedyncz\w*|indywidualn\w*|jedn(?:a|ego|emu|ym|en|ej|o)|tylko jeden)\b'
PERSON = r'\b(?:pracown\w*|uzytkown\w*|osob\w*|zgloszen\w*|klient\w*)\b'
# Stop words and generic question stems are excluded from content coverage.
NOISE = {'co','jak','jaki','jaka','jakie','kto','kiedy','czy','ile','gdzie','jest','sa','sie','to','te','ten','ta','i','oraz','lub','w','z','ze','do','na','dla','o','po','od','przy','bez','a','nie','tylko','jesli','jezeli','gdy','nalezy','powinien','powinna','mozna','zrobic','problem','problemu','awaria','awarie','przypadku','dotyczy','sposob','sposobie'}
GENERIC_STEMS = ('pojedyncz','indywidualn','jedn','zglosz','pracown','uzytkown','osob','klient','postepow','procedur','obslug','priorytet','eskal','diagnost','przekaz','polacz')

def words(value):
    return re.findall(r'[^\W_]+', plain(value))

def content_terms(question):
    return sorted({x for x in words(question) if len(x) >= 3 and x not in NOISE
                   and not any(x.startswith(s) for s in GENERIC_STEMS)})

def term_match(term, tokens):
    if term in tokens:
        return True
    # Approximation of Polish inflections, not a full stemmer. Short codes exact only.
    return len(term) >= 5 and any(len(t) >= 5 and term[:5] == t[:5] for t in tokens)

def coverage(terms, text):
    tokens = set(words(text))
    return sum(term_match(t, tokens) for t in terms) / len(terms) if terms else 0.0

PROCEDURE = r'\b(?:co (?:nalezy )?zrobic|jak (?:postepowac|obsluzyc|rozwiazac)|procedur\w*|postepowan\w*|obslug\w*|eskalac\w*|priorytet\w*)\b'

def plan(question):
    q = plain(question)
    individual = bool(re.search(INDIVIDUAL, q) and re.search(PERSON, q) and re.search(PROCEDURE, q))
    # Do not mistake explicitly requested folder/object cases for a single-person case.
    if re.search(r'\b(?:jeden|jednego|jednym)\s+(?:folder\w*|plik\w*|zasob\w*)', q):
        individual = False
    if re.search(r'\b(?:porownaj|roznice|wszystkie|zbiorcze|zarowno)\b', q):
        individual = False
    anchors = sorted({plain(x) for x in re.findall(r'\b[A-Z][A-Z0-9]{1,15}\b', question)})
    variants = [question]
    if individual:
        variants.append(question + ' pojedyncze indywidualne zgłoszenie użytkownika obsługa postępowanie')
    return {'intent': 'individual_procedure' if individual else 'general', 'variants': variants, 'anchors': anchors, 'content_terms': content_terms(question)}

def evidence(question_plan, text):
    if question_plan['intent'] != 'individual_procedure':
        return 0.0
    body = plain(text)
    tokens = set(re.findall(r'[^\W_]+', body))
    if question_plan.get('anchors') and not set(question_plan['anchors']).issubset(tokens):
        return 0.0
    if not question_plan.get('anchors') and question_plan.get('content_terms') and coverage(question_plan['content_terms'], body) == 0:
        return 0.0
    # A single folder is not a single user. Require nearby person/report terms.
    sentences = re.split(r'[.!?\n;]+', body)
    matched = any(re.search(INDIVIDUAL + r'\s+' + PERSON, s) for s in sentences)
    if not matched:
        return 0.0
    actions = sum(bool(re.search(p, body)) for p in (r'\bobslug\w*', r'\bpriorytet\w*', r'\b(?:przekaz\w*|eskal\w*)', r'\bdiagnost\w*'))
    return 0.45 + 0.1375 * actions

def clean_answer(answer):
    """Remove only a repeated Q/A appendix when an answer precedes it.
    Do not silently drop distinct content or rewrite factual claims.
    """
    match = re.search(r'(?im)^\s*pytanie\s*:', answer)
    if not match or not answer[:match.start()].strip():
        return answer
    tail = answer[match.end():]
    response = re.search(r'(?im)^\s*odpowiedz\s*:|^\s*odpowiedź\s*:', tail)
    if not response:
        return answer
    first = answer[:match.start()].strip()
    second = tail[response.end():].strip()
    # Only remove exact normalized repeats; similar but distinct information stays.
    normalize = lambda s: re.sub(r'[^\w]+', '', plain(s))
    return first if normalize(first) == normalize(second) else answer


def procedure_missing(question, answer, selected):
    """Heuristic coverage only; does not establish factual correctness."""
    p = plan(question)
    if p['intent'] != 'individual_procedure' or not re.search(r'\b(?:co (?:nalezy )?zrobic|jak postepowac|procedur\w*)\b', plain(question)):
        return []
    direct = [c.text for _, _, c, d in selected if d.get('intent_score', 0) >= .72]
    if not direct:
        return []
    body, result = plain(' '.join(direct)), plain(answer)
    checks = {
        'priorytet': r'\bpriorytet\w*',
        'dalsza eskalacja': r'\b(?:przekaz\w*|eskal\w*)',
        'diagnostyka': r'\b(?:diagnost\w*|sprawdz\w*)',
    }
    return [label for label, pat in checks.items() if re.search(pat, body) and not re.search(pat, result)]

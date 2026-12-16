"""Server-owned issue ledger. No model-supplied status or ID becomes trusted metadata."""
from copy import deepcopy
import hashlib
import re
import unicodedata


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def norm(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def configuration():
    from .models import KnowledgeReviewConfiguration
    cfg = KnowledgeReviewConfiguration.objects.filter(pk=1).first()
    return (cfg.max_auto_cycles, cfg.optional_suggestions) if cfg else (3, False)


def state(report):
    """Bootstrap v4.16.4 reports without pretending older answers are known."""
    existing = (report or {}).get('review_state')
    if isinstance(existing, dict) and existing.get('version') == 1:
        return deepcopy(existing)
    result = {'version': 1, 'cycles': 0, 'next_id': 1, 'issues': []}
    for issue in (report or {}).get('missing', []):
        append_issue(result, issue)
    return result


def append_issue(st, issue):
    item = {key: issue[key] for key in ('label', 'question', 'reason', 'critical', 'suggestion') if key in issue}
    item.setdefault('suggestion', '')
    item.update(id='Q%04d' % st['next_id'], status='open', answers=[], evidence='', resolution='')
    st['next_id'] += 1
    st['issues'].append(item)
    return item


def has_evidence(text, quote):
    return isinstance(quote, str) and bool(norm(quote)) and norm(quote) in norm(text)


def requirements(st, unchanged):
    # Already resolved issues cannot reappear merely because an unchanged draft is re-read.
    return [deepcopy(i) for i in st['issues'] if not unchanged or i['status'] == 'open']


def record_answers(st, answers, user_id):
    st = deepcopy(st)
    by_id = {i['id']: i for i in st['issues']}
    for answer in answers:
        if answer.get('answer', '').strip() and answer.get('id') in by_id:
            by_id[answer['id']]['answers'].append({'text': answer['answer'].strip(), 'user_id': user_id})
    return st


def reconcile(st, checks, expected, new_issues, text, *, changed, previous_text=''):
    """Every expected ID must be checked exactly once. Resolved requires textual evidence.
    New blockers are allowed only on changed content and must be explicitly classified critical.
    """
    result = deepcopy(st)
    if not isinstance(checks, list):
        raise ValueError('Brak wyników weryfikacji pytań.')
    wanted = {i['id'] for i in expected}
    seen = set()
    by_id = {i['id']: i for i in result['issues']}
    for c in checks:
        if not isinstance(c, dict) or c.get('id') not in wanted or c['id'] in seen or c.get('status') not in ('resolved', 'open') or not isinstance(c.get('evidence'), str) or not isinstance(c.get('reason'), str):
            raise ValueError('Nieprawidłowy wynik weryfikacji pytania.')
        seen.add(c['id'])
        item = by_id[c['id']]
        if changed:
            item.pop('automatic_review', None)
            item.pop('human_review', None)
        if c['status'] == 'resolved' and has_evidence(text, c['evidence']):
            item.update(status='resolved', evidence=c['evidence'], resolution=c['reason'])
        else:
            item.update(status='open', evidence='', resolution=c['reason'])
    if seen != wanted:
        raise ValueError('Model nie zweryfikował wszystkich wymaganych pytań.')
    if changed:
        for issue in new_issues:
            if not issue['critical']:
                continue
            quote=issue.get('change_evidence','')
            change_type=issue.get('change_type')
            if change_type=='introduced':
                grounded=has_evidence(text,quote) and not has_evidence(previous_text,quote)
            elif change_type=='removed':
                grounded=has_evidence(previous_text,quote) and not has_evidence(text,quote)
            else:
                grounded=False
            if not grounded:
                # Unsupported model claim cannot silently become a new blocking question.
                continue
            # This is not a semantic matcher; model is instructed to reuse IDs for same issue.
            if any(norm(issue['question']) == norm(i['question']) or norm(issue['label']) == norm(i['label']) for i in result['issues']):
                continue
            append_issue(result, issue)
    return result


def attach(report, st):
    report = deepcopy(report)
    report['review_state'] = deepcopy(st)
    report['missing'] = [{**{k: i[k] for k in ('label','question','reason','critical','suggestion')}, 'id': i['id']} for i in st['issues'] if i['status']=='open']
    return report


def confirm_issue(st, issue_id, text, evidence, reason, user_id):
    """Explicit human review of a question, not an override of comparison conflicts."""
    if not reason.strip() or len(reason)>2000 or len(evidence)>3000 or not has_evidence(text, evidence):
        raise ValueError('Podaj dosłowny fragment aktualnej treści oraz uzasadnienie (maks. 2000 znaków).')
    result=deepcopy(st)
    item=next((i for i in result['issues'] if i['id']==issue_id and i['status']=='open'),None)
    if item is None:
        raise ValueError('Nie znaleziono otwartego pytania.')
    item.update(status='resolved', evidence=evidence, resolution=reason, human_review={'user_id':user_id,'draft_hash':sha(text)})
    return result


# Known audit-only sections in legacy drafts. Never silently remove from source;
# regeneration uses these sections as input, but must not emit their headings.
AUDIT_HEADINGS = re.compile(r'^\s*#{1,6}\s*(?:Uzupełnienia potwierdzone przez autora|Doprecyzowanie z odpowiedzi autora|Syntetyczne uzupełnienie treści|Uwagi o zgodności i brakach|Pytania do autora|Uzgodniona treść po odpowiedziach autora|Historia analiz|Raport analizy)\s*$', re.I|re.M)


def clean_output(text):
    return isinstance(text,str) and bool(text.strip()) and not AUDIT_HEADINGS.search(text)


REWRITE_TASK = '''Przebuduj dokument jako jedną samodzielną instrukcję gotową do RAG, nie dopisuj aneksu. Rozmieść potwierdzone odpowiedzi w odpowiednich istniejących sekcjach, zastąp sprzeczne stare sformułowania najnowszymi jawnymi odpowiedziami autora. Połącz powtarzające się sekcje, usuń duplikaty oraz raporty analizy, pytania, sugestie i historię rozmowy z treści wynikowej. Zachowaj wszystkie unikalne potwierdzone fakty, kroki, parametry, wyjątki i tabele. Oryginał jest materiałem pomocniczym, nie przywracaj zapisów później skorygowanych. Nie wprowadzaj nowych faktów. Jeśli nie da się rozstrzygnąć rzeczywistej sprzeczności, jawnie ją wskaż w treści; nie zgaduj. Zwróć pełny Markdown w polu markdown.'''

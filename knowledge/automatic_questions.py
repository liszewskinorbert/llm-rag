"""Targeted, two-pass question resolution for an unchanged saved draft."""
from copy import deepcopy
from . import review_convergence as c


def exact_quote(text, quote):
    return isinstance(quote, str) and 0 < len(quote) <= 3000 and bool(quote.strip()) and quote in text


def checked_rows(data, expected):
    if not isinstance(data, dict) or not isinstance(data.get('checks'), list):
        raise ValueError('Brak wyników weryfikacji pytań.')
    rows = {}
    for row in data['checks']:
        if (not isinstance(row, dict) or not isinstance(row.get('id'), str)
                or row['id'] not in expected or row['id'] in rows
                or row.get('status') not in ('resolved', 'open', 'conflict')
                or not isinstance(row.get('evidence'), str)
                or not isinstance(row.get('reason'), str)
                or not row['reason'].strip() or len(row['reason']) > 2000):
            raise ValueError('Nieprawidłowa odpowiedź weryfikatora pytań.')
        rows[row['id']] = row
    if set(rows) != set(expected):
        raise ValueError('Model nie ocenił wszystkich pytań.')
    return rows


FIND_TASK = """Sprawdź WYŁĄCZNIE pytania z question_requirements na podstawie pełnej zapisanej treści document. Nie przeprowadzaj nowego audytu, nie twórz nowych pytań, nie poprawiaj dokumentu. Każdy ID oceń dokładnie raz. resolved wyłącznie gdy dosłowny fragment aktualnego dokumentu w pełni odpowiada na pytanie w jego zakresie i nie istnieje w pozostałej treści sprzeczny zapis. evidence ma być jednym ciągłym cytatem dokładnie skopiowanym z document, bez wielokropków ani parafrazy. Jeśli informacja jest już podana wprost lub wynika jednoznacznie z jawnego zakresu, nie wymagaj kolejnego potwierdzenia. Nie wymagaj hipotetycznych wyjątków poza zakresem. Pytania o tę samą informację, nawet różnie sformułowane, oceń konsekwentnie i użyj tego samego cytatu, jeśli odpowiada na każde z nich. Nie zamykaj pytania na podstawie niepotwierdzonej sugestii. Przy sprzeczności zwróć conflict; przy braku odpowiedzi lub niepewności open. reason: konkretne uzasadnienie po polsku, maksymalnie 2000 znaków. Dla open/conflict evidence może być pusty."""
VERIFY_TASK = """Niezależnie sprawdź każde pytanie z question_requirements. W proposals znajdują się proponowane cytaty, nie są wiążące. Oceń pełny document, także fragmenty poza cytatem. Zwróć resolved tylko jeśli ten dokładny cytat rzeczywiście odpowiada na całe pytanie i żaden inny fragment nie przeczy odpowiedzi. Nie wymyślaj faktów ani nowych wymagań. Przy akceptacji skopiuj dokładnie ten sam cytat. Jeśli cytat jest niepełny, niejasny, nie występuje w dokumencie albo pozostaje brak, zwróć open. Jeśli istnieje sprzeczność, zwróć conflict. Oceń każdy przekazany ID dokładnie raz i uzasadnij po polsku."""


def resolve(report, text, ask, user_id, timestamp):
    """ask(task,payload) uses the existing policy-checked OpenAI provider.
    Only matching independent verdicts with a literal quote close an issue.
    No report or comparison metadata supplied by the model is ever accepted.
    """
    st = c.state(report)
    questions = [{k: i[k] for k in ('id', 'label', 'question', 'reason', 'critical')}
                 for i in st['issues'] if i['status'] == 'open']
    if not questions:
        return deepcopy(report), 0, 0
    ids = {i['id'] for i in questions}
    first = checked_rows(ask(FIND_TASK, {'document': text, 'question_requirements': questions}), ids)
    eligible = {key: row for key, row in first.items()
                if row['status'] == 'resolved' and exact_quote(text, row['evidence'])}
    second = {}
    if eligible:
        second = checked_rows(ask(VERIFY_TASK, {'document': text,
            'question_requirements': [q for q in questions if q['id'] in eligible],
            'proposals': list(eligible.values())}), set(eligible))
    count = 0
    for item in st['issues']:
        key = item['id']
        if key not in first:
            continue
        one, two = first[key], second.get(key)
        verified = (key in eligible and two is not None and two['status'] == 'resolved'
                    and two['evidence'] == one['evidence'] and exact_quote(text, two['evidence']))
        item['automatic_review'] = {'draft_hash': c.sha(text), 'user_id': user_id,
            'timestamp': timestamp, 'first_status': one['status'],
            'second_status': two['status'] if two else 'not_checked',
            'first_reason': one['reason'], 'second_reason': two['reason'] if two else '',
            'verified': verified}
        if verified:
            item.update(status='resolved', evidence=one['evidence'], resolution=two['reason'])
            count += 1
        else:
            item.update(status='open', evidence='', resolution=(two or one)['reason'])
            if one['status'] == 'resolved' and not verified:
                item['resolution'] = 'Nie potwierdzono dosłownego cytatu lub zgodności obu ocen. ' + item['resolution']
            # A detected contradiction must not become an optional, nonblocking note.
            if one['status'] == 'conflict' or (two and two['status'] == 'conflict'):
                item['critical'] = True
    return c.attach(report, st), count, len(questions)-count

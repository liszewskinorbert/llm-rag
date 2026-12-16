"""Lokalne reguły ekstrakcji. Wyłącznie generator wzorców, poza rankingiem i LLM."""
import re
from .routing_core import contains_potential_secret

# Pytania specjalistyczne dla procedur HelpDesk. Wartości pochodzą z bieżącego indeksu.
RULES = [
    ('Utrata urządzenia służbowego jest incydentem (P[1-4])',
     'Jaki priorytet ma utrata służbowego laptopa lub telefonu?'),
    ('Zgodę na „Wyślij jako” zatwierdza ([^.;]+)',
     'Kto zatwierdza zgodę na „Wyślij jako” dla skrzynki współdzielonej?'),
    ('Gdy samoobsługa nie działa, zgłoszenie przekazuje się do zespołu ([^.]+)',
     'Do jakiego zespołu trafia zgłoszenie, gdy samoobsługowy reset hasła nie działa?'),
    ('Domyślny maksymalny okres czasowego dostępu wynosi ([0-9]+ dni)',
     'Jaki jest domyślny maksymalny okres czasowego dostępu do folderu sieciowego?'),
    ('Zgłoś wiadomość przez przycisk „([^”]+)” w Outlooku',
     'Jak nazywa się przycisk w Outlooku do zgłaszania podejrzanej wiadomości?'),
    ('W biurze szkoleniowym właściwą kolejką jest „([^”]+)”',
     'Jaka jest nazwa kolejki drukowania w biurze szkoleniowym?'),
    ('Kiedy utracono telefon używany do MFA, zastosuj dodatkowo procedurę (HD-[0-9]+)',
     'Którą dodatkową procedurę zastosować po utracie telefonu używanego do MFA?'),
    ('sprawdź proces dostępu (HD-[0-9]+) zamiast ponownie instalować klienta',
     'Która procedura dotyczy sytuacji, gdy VPN działa, ale jeden folder się nie otwiera?'),
    ('Planowane okno aktualizacji stacji [^.]*?przypada na [^0-9.]*([0-9:]+)[–-]([0-9:]+)',
     'Od której do której godziny zaplanowano okno aktualizacji stacji?'),
    ('P1 — [^.]+[.] Pierwsza reakcja: do ([0-9]+ minut)',
     'Jaki jest maksymalny czas pierwszej reakcji na incydent P1?'),
    ('W zgłoszeniu zapisz (godzinę), (nadawcę) i (temat)',
     'Jakie trzy informacje zapisać w zgłoszeniu podejrzanej wiadomości przed kliknięciem?'),
    ('zdalnego wymazania; decyzję zatwierdza ([^.]+)',
     'Kto zatwierdza decyzję o zdalnym wymazaniu utraconego urządzenia służbowego?'),
    ('Jeżeli problem z VPN dotyczy pojedynczego [^.]+?indywidualnie przez ([^.]+)',
     'Kto indywidualnie obsługuje zgłoszenie problemu z VPN pojedynczego użytkownika?'),
    ('HelpDesk obsługuje zwykłą kolejkę w dni robocze ([0-9:]+)[–-]([0-9:]+)',
     'W jakich godzinach HelpDesk obsługuje zwykłą kolejkę w dni robocze?'),
    ('ta sama aktualizacja ponownie kończy się błędem, przekaż zgłoszenie do zespołu ([^.]+)',
     'Który zespół przejmuje kolejną nieudaną aktualizację po ponownym uruchomieniu stacji?'),
    ('Wybierz w portalu kategorię „([^”]+)”, podaj ścieżkę',
     'Jaką kategorię w portalu wybrać we wniosku o dostęp do folderu sieciowego?'),
    ('(?:Jeśli|Jeżeli) dostępu nie ma również w przeglądarce, skieruj zgłoszenie do zespołu (.+?) z numerem',
     'Do jakiego zespołu skierować brak dostępu do skrzynki także w przeglądarce?'),
    ('Jeśli kolejka [^,]+ nie działa dla wszystkich osób na piętrze, HelpDesk przekazuje zgłoszenie do ([^;]+)',
     'Do kogo HelpDesk przekazuje awarię kolejki drukowania obejmującą wszystkie osoby na piętrze?'),
    ('Przypadek podania hasła [^.]*?jest incydentem (P[1-4])',
     'Jaki priorytet ma podanie hasła na podejrzanej stronie?'),
    ('Jeżeli co najmniej trzy osoby z różnych lokalizacji [^.]*?oznacz awarię jako (P[1-4])',
     'Jaki priorytet ma taki sam problem z VPN zgłoszony w 15 minut przez trzy osoby z różnych lokalizacji?'),
]
PATTERNS = [(re.compile(pattern, re.I),q) for pattern,q in RULES]


def natural(docs, limit):
    from .models import Chunk
    primary, generic, conflicts = {}, {}, set()

    def add(pool, q, values, evidence, chunk):
        values = [v.strip(' .') for v in values]
        if (not all(values) or max(map(len,values))>100 or contains_potential_secret(q+' '+evidence)
                or '@' in evidence or len(q)>350 or len(evidence)>600):
            return
        if q in pool:
            if pool[q]['terms'].casefold() != ';'.join(values).casefold():
                conflicts.add(q)
            return
        pool[q] = dict(q=q, terms=';'.join(values), doc=chunk.document_id, kind='naturalne',
                       evidence=evidence, ref_chunk=chunk.pk, ref_page=chunk.page_number,
                       ref_file=chunk.document.filename)

    chunks = Chunk.objects.using(docs.db).filter(document__in=docs).select_related('document').only(
        'text','document__filename','page_number').order_by('document_id','position')
    for ch in chunks.iterator():
        for line in ch.text.splitlines():
            text = ' '.join(line.split()).strip('#* ')
            if not text or len(text)>2000 or contains_potential_secret(text):
                continue
            for pattern,q in PATTERNS:
                match = pattern.search(text)
                if match:
                    add(primary,q,match.groups(),text if len(text)<=600 else match.group(),ch)
            # Niezależne od nazw dokumentów wzorce pól, terminów i odpowiedzialności.
            m = re.fullmatch(r'([A-Za-zĄ-Żąćęłńóśźż][\w /()-]{2,60}):\s+([^;:.]{2,80})[.]?',text)
            if m and m[1].casefold() not in ('wersja','data','data opracowania','przeznaczenie'):
                add(generic, f'Jaką wartość ma pole „{m[1]}” w dokumencie „{ch.document.filename}”?',
                    [m[2]],text,ch)
            for sentence in re.split(r'(?<=[.!?])\s+',text):
                m=re.fullmatch(r'(.{5,90}?) wynosi ([^.;]{1,60})[.]?',sentence)
                if m:
                    add(generic, f'Ile wynosi {m[1][0].lower()+m[1][1:]}?', [m[2]],sentence,ch)
                m=re.fullmatch(r'Za (.{3,70}?) odpowiada ([^.;]{3,80})[.]?',sentence)
                if m:
                    add(generic, f'Kto odpowiada za {m[1]}?', [m[2]],sentence,ch)
                m=re.fullmatch(r'(P[1-4]) — (.{4,120})[.]',sentence)
                if m:
                    add(generic,f'Jaki priorytet ma przypadek opisany jako „{m[2]}”?',[m[1]],sentence,ch)
    ordered = [primary[q] for _,q in PATTERNS if q in primary] + list(generic.values())
    return [c for c in ordered if c['q'] not in conflicts][:limit]

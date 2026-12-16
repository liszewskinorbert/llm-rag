"""Reproducible Polish robustness tests. Variants never depend on the search engine."""
import re
from statistics import mean

LABELS = {'original':'Oryginał', 'case':'Fleksja', 'plural':'Liczba mnoga',
          'ascii':'Bez polskich znaków', 'typo':'Literówka', 'synonym':'Synonimy',
          'spoken':'Język potoczny', 'order':'Zmiana szyku', 'short':'Skróty techniczne'}
FOLD = str.maketrans('ąćęłńóśźżĄĆĘŁŃÓŚŹŻ','acelnoszzACELNOSZZ')
# Only transform ordinary words outside identifiers and quoted UI labels.
TOKENS = re.compile(r'„[^”]*”|“[^”]*”|"[^"]*"|`[^`]*`|[\w@]+(?:[-.:/@][\w@]+)*')
EXPAND = {'VPN':'wirtualna sieć prywatna','MFA':'uwierzytelnianie wieloskładnikowe'}
# Exact question keys avoid assigning paraphrases by position in a changing corpus.
FORMS = {
    'Jaki priorytet ma utrata służbowego laptopa lub telefonu?': (
        'Jaki priorytet przypisano utracie służbowego laptopa lub telefonu?',
        'Jaki priorytet ma utrata służbowych laptopów lub telefonów?',
        'Jaki priorytet ma zgubienie służbowego laptopa lub telefonu?',
        'Zgubiłem służbowy laptop albo telefon. Jaki to priorytet?',
        'Utrata służbowego laptopa lub telefonu ma jaki priorytet?',
    ),
    'Kto zatwierdza zgodę na „Wyślij jako” dla skrzynki współdzielonej?': (
        'Kto zatwierdza zgodę na „Wyślij jako”, gdy chodzi o skrzynkę współdzieloną?',
        'Kto zatwierdza zgodę na „Wyślij jako” dla skrzynek współdzielonych?',
        'Kto akceptuje zgodę na „Wyślij jako” dla skrzynki współdzielonej?',
        'Chcę używać „Wyślij jako” dla skrzynki współdzielonej. Kto daje zgodę?',
        'Dla skrzynki współdzielonej kto zatwierdza zgodę na „Wyślij jako”?',
    ),
    'Do jakiego zespołu trafia zgłoszenie, gdy samoobsługowy reset hasła nie działa?': (
        'Któremu zespołowi przekazuje się zgłoszenie, gdy samoobsługowy reset hasła nie działa?',
        'Do jakiego zespołu trafiają zgłoszenia, gdy samoobsługowy reset hasła nie działa?',
        'Do jakiego zespołu trafia zgłoszenie, gdy samodzielny reset hasła nie działa?',
        'Nie działa mi reset hasła w samoobsłudze. Do którego zespołu idzie zgłoszenie?',
        'Gdy samoobsługowy reset hasła nie działa, do jakiego zespołu trafia zgłoszenie?',
    ),
    'Jaki jest domyślny maksymalny okres czasowego dostępu do folderu sieciowego?': (
        'Na jaki maksymalny okres domyślnie przyznaje się czasowy dostęp do folderu sieciowego?',
        'Jaki jest domyślny maksymalny okres czasowego dostępu do folderów sieciowych?',
        'Jaki jest domyślny maksymalny okres tymczasowego dostępu do folderu sieciowego?',
        'Na jak długo maksymalnie dostanę domyślnie czasowy dostęp do folderu w sieci?',
        'Dla czasowego dostępu do folderu sieciowego jaki jest domyślny maksymalny okres?',
    ),
    'Jak nazywa się przycisk w Outlooku do zgłaszania podejrzanej wiadomości?': (
        'Jak nazywa się przycisk w Outlooku, którym zgłasza się podejrzaną wiadomość?',
        'Jak nazywa się przycisk w Outlooku do zgłaszania podejrzanych wiadomości?',
        'Jak nazywa się przycisk w Outlooku do zgłaszania podejrzanego maila?',
        'Mam podejrzanego maila w Outlooku. Jak się nazywa przycisk do zgłoszenia go?',
        'Do zgłaszania podejrzanej wiadomości w Outlooku jak nazywa się przycisk?',
    ),
    'Jaka jest nazwa kolejki drukowania w biurze szkoleniowym?': (
        'Jak nazywa się kolejka drukowania w biurze szkoleniowym?',
        '',
        'Jaka jest nazwa kolejki wydruku w biurze szkoleniowym?',
        'Chcę coś wydrukować w biurze szkoleniowym. Jak się nazywa kolejka?',
        'W biurze szkoleniowym jaka jest nazwa kolejki drukowania?',
    ),
    'Którą dodatkową procedurę zastosować po utracie telefonu używanego do MFA?': (
        'Którą dodatkową procedurę zastosować, gdy utracono telefon używany do MFA?',
        '',
        'Którą dodatkową procedurę zastosować po zgubieniu telefonu używanego do MFA?',
        'Zgubiłem telefon do MFA. Którą dodatkową procedurę mam zastosować?',
        'Po utracie telefonu używanego do MFA którą dodatkową procedurę zastosować?',
    ),
    'Która procedura dotyczy sytuacji, gdy VPN działa, ale jeden folder się nie otwiera?': (
        'Z której procedury skorzystać, gdy VPN działa, ale jeden folder się nie otwiera?',
        '',
        'Która procedura dotyczy sytuacji, gdy VPN działa, ale jeden katalog się nie otwiera?',
        'VPN mi działa, ale nie mogę otworzyć jednego folderu. Która procedura tu pasuje?',
        'Gdy VPN działa, ale jeden folder się nie otwiera, która procedura dotyczy tej sytuacji?',
    ),
    'Od której do której godziny zaplanowano okno aktualizacji stacji?': (
        'W jakich godzinach zaplanowano okno aktualizacji stacji?',
        '',
        'Od której do której godziny przewidziano okno aktualizacji stacji?',
        'O której zaczyna się i kończy okno aktualizacji stacji?',
        'Okno aktualizacji stacji zaplanowano od której do której godziny?',
    ),
    'Jaki jest maksymalny czas pierwszej reakcji na incydent P1?': (
        'W jakim maksymalnym czasie trzeba po raz pierwszy zareagować na incydent P1?',
        'Jaki jest maksymalny czas pierwszej reakcji na incydenty P1?',
        'Jaki jest najdłuższy dopuszczalny czas pierwszej reakcji na incydent P1?',
        'Ile najwyżej można czekać na pierwszą reakcję przy incydencie P1?',
        'Dla incydentu P1 jaki jest maksymalny czas pierwszej reakcji?',
    ),
    'Jakie trzy informacje zapisać w zgłoszeniu podejrzanej wiadomości przed kliknięciem?': (
        'Które trzy informacje zapisać, zgłaszając podejrzaną wiadomość przed kliknięciem?',
        '',
        'Jakie trzy dane zapisać w zgłoszeniu podejrzanej wiadomości przed kliknięciem?',
        'Jeszcze nie kliknąłem. Jakie trzy rzeczy wpisać w zgłoszeniu podejrzanej wiadomości?',
        'Przed kliknięciem jakie trzy informacje zapisać w zgłoszeniu podejrzanej wiadomości?',
    ),
    'Kto zatwierdza decyzję o zdalnym wymazaniu utraconego urządzenia służbowego?': (
        'Kto zatwierdza decyzję, aby zdalnie wymazać utracone urządzenie służbowe?',
        'Kto zatwierdza decyzję o zdalnym wymazaniu utraconych urządzeń służbowych?',
        'Kto akceptuje decyzję o zdalnym wymazaniu utraconego urządzenia służbowego?',
        'Zgubiłem służbowy sprzęt. Kto zatwierdza decyzję o jego zdalnym wymazaniu?',
        'Decyzję o zdalnym wymazaniu utraconego urządzenia służbowego zatwierdza kto?',
    ),
    'Kto indywidualnie obsługuje zgłoszenie problemu z VPN pojedynczego użytkownika?': (
        'Przez kogo indywidualnie obsługiwane jest zgłoszenie problemu z VPN pojedynczego użytkownika?',
        'Kto indywidualnie obsługuje zgłoszenia problemów z VPN pojedynczego użytkownika?',
        'Kto indywidualnie zajmuje się zgłoszeniem problemu z VPN pojedynczego użytkownika?',
        'Tylko u mnie nie działa VPN. Kto obsłuży moje zgłoszenie indywidualnie?',
        'Kto obsługuje indywidualnie zgłoszenie problemu z VPN pojedynczego użytkownika?',
    ),
    'W jakich godzinach HelpDesk obsługuje zwykłą kolejkę w dni robocze?': (
        'W jakich godzinach zwykła kolejka jest obsługiwana przez HelpDesk w dni robocze?',
        '',
        'W jakich godzinach HelpDesk obsługuje standardową kolejkę w dni robocze?',
        'Od której do której HelpDesk zajmuje się zwykłą kolejką w dni robocze?',
        'W dni robocze w jakich godzinach HelpDesk obsługuje zwykłą kolejkę?',
    ),
    'Który zespół przejmuje kolejną nieudaną aktualizację po ponownym uruchomieniu stacji?': (
        'Do którego zespołu trafia kolejna nieudana aktualizacja po ponownym uruchomieniu stacji?',
        '',
        'Który zespół przejmuje kolejną nieudaną aktualizację po restarcie stacji?',
        'Po restarcie stacji aktualizacja znowu się nie udała. Który zespół to przejmuje?',
        'Po ponownym uruchomieniu stacji który zespół przejmuje kolejną nieudaną aktualizację?',
    ),
    'Jaką kategorię w portalu wybrać we wniosku o dostęp do folderu sieciowego?': (
        'Którą kategorię wybrać w portalu, wnioskując o dostęp do folderu sieciowego?',
        'Jaką kategorię w portalu wybrać we wnioskach o dostęp do folderu sieciowego?',
        'Jaką kategorię w portalu wybrać we wniosku o dostęp do katalogu sieciowego?',
        'Chcę dostać dostęp do folderu w sieci. Jaką kategorię kliknąć we wniosku w portalu?',
        'We wniosku o dostęp do folderu sieciowego jaką kategorię wybrać w portalu?',
    ),
    'Do jakiego zespołu skierować brak dostępu do skrzynki także w przeglądarce?': (
        'Któremu zespołowi zgłosić brak dostępu do skrzynki także w przeglądarce?',
        'Do jakiego zespołu skierować brak dostępu do skrzynek także w przeglądarce?',
        'Do jakiego zespołu skierować brak dostępu do skrzynki również w przeglądarce?',
        'Do skrzynki nie mogę wejść nawet w przeglądarce. Któremu zespołowi to zgłosić?',
        'Gdy także w przeglądarce brakuje dostępu do skrzynki, do jakiego zespołu to skierować?',
    ),
    'Do kogo HelpDesk przekazuje awarię kolejki drukowania obejmującą wszystkie osoby na piętrze?': (
        'Komu HelpDesk przekazuje awarię kolejki drukowania obejmującą wszystkie osoby na piętrze?',
        '',
        'Do kogo HelpDesk przekazuje awarię kolejki wydruku obejmującą wszystkie osoby na piętrze?',
        'Nikomu na piętrze nie działa kolejka drukowania. Do kogo HelpDesk to przekazuje?',
        'Awarię kolejki drukowania obejmującą wszystkie osoby na piętrze HelpDesk przekazuje do kogo?',
    ),
    'Jaki priorytet ma podanie hasła na podejrzanej stronie?': (
        'Jaki priorytet przypisuje się podaniu hasła na podejrzanej stronie?',
        'Jaki priorytet ma podanie haseł na podejrzanej stronie?',
        'Jaki priorytet ma wpisanie hasła na podejrzanej stronie?',
        'Wpisałem hasło na podejrzanej stronie. Jaki to priorytet?',
        'Podanie hasła na podejrzanej stronie ma jaki priorytet?',
    ),
    'Jaki priorytet ma taki sam problem z VPN zgłoszony w 15 minut przez trzy osoby z różnych lokalizacji?': (
        'Jaki priorytet ma taki sam problem z VPN, który w 15 minut zgłosiły trzy osoby z różnych lokalizacji?',
        '',
        'Jaki priorytet ma identyczny problem z VPN zgłoszony w 15 minut przez trzy osoby z różnych lokalizacji?',
        'W 15 minut trzy osoby z różnych miejsc zgłosiły ten sam problem z VPN. Jaki to priorytet?',
        'W 15 minut trzy osoby z różnych lokalizacji zgłosiły taki sam problem z VPN. Jaki ma priorytet?',
    ),
}


def _ordinary(word):
    return word.isalpha() and (word.islower() or word.istitle()) and word not in {'Outlook','Outlooku'}


def variants(q):
    tokens = list(TOKENS.finditer(q))
    plain = TOKENS.sub(lambda m: m[0].translate(FOLD) if _ordinary(m[0]) else m[0], q)
    yield 'ascii', plain
    for m in sorted(tokens, key=lambda x:-len(x[0])):
        word = m[0]
        if len(word)<6 or not word.islower() or not word.isalpha():
            continue
        mid = len(word)//2
        if word[mid-1]!=word[mid]:
            j = m.start()+mid
            yield 'typo', q[:j-1]+q[j]+q[j-1]+q[j+1:]
            break
    if q in FORMS:
        yield from zip(('case','plural','synonym','spoken','order'), FORMS[q])
    for m in tokens:
        if m[0] in EXPAND:
            yield 'short', q[:m.end()]+' ('+EXPAND[m[0]]+')'+q[m.end():]
            break


def expand(cases):
    if any('variant' in c for c in cases):
        raise ValueError('Seria zawiera już warianty. Powtórz ją bez opcji --robustness.')
    if len(cases)>20:
        raise ValueError('Wybierz do 20 pytań bazowych.')
    originals = [dict(c, variant='original', category=LABELS['original'], original_q=c['q'], family=i)
                 for i,c in enumerate(cases,1)]
    seen = {' '.join(c['q'].casefold().split()) for c in originals}
    result = list(originals)
    for entry in originals:
        for key,text in variants(entry['q']):
            normalized = ' '.join(text.casefold().split())
            if not normalized or normalized in seen or len(text)>350:
                continue
            seen.add(normalized)
            result.append(dict(entry,q=text,variant=key,category=LABELS[key]))
    return result


def report(rows, previous=()):
    grouped = {key:[] for key in LABELS}
    originals = {r['family']:r for r in rows if r.get('variant')=='original'}
    old = {(r['family'],r['variant'],r['q']):r for r in previous if r.get('variant')}
    for r in rows:
        if r.get('variant') in grouped:
            grouped[r['variant']].append(r)
    result=[]
    for key,items in grouped.items():
        if not items:
            continue
        valid=[r for r in items if not r['error']]
        top=[r.get('doc_r1',r.get('top')) for r in valid]
        top=[v for v in top if v is not None]
        lost=gained=pairs=0
        delta=[]
        for r in valid:
            src=originals.get(r['family'])
            if key!='original' and src and not src['error']:
                pairs+=1
                lost+=int(src['ok'] and not r['ok'])
                gained+=int(r['ok'] and not src['ok'])
            b=old.get((r['family'],key,r['q']))
            if b and not b['error']:
                delta.append(int(r['ok'])-int(b['ok']))
        hits=sum(bool(r['ok']) for r in valid)
        result.append(dict(key=key,title=LABELS[key],n=len(items),hits=hits,
            rate=round(100*hits/len(items),1),errors=len(items)-len(valid),
            top=round(100*mean(top),1) if top else None,top_n=len(top),
            ms=round(mean(r['elapsed'] for r in valid),1) if valid else None,
            lost=lost,gained=gained,pairs=pairs,delta=sum(delta) if delta else None,common=len(delta)))
    return result


def lines(rows,previous=()):
    for g in report(rows,previous):
        text = f"{g['title']} · {g['hits']}/{g['n']} ({g['rate']}%) · błędy {g['errors']}"
        if g['top_n']:
            text+=f" · dokument TOP 1 {g['top']}%"
        if g['pairs']:
            text+=f" · względem oryginału −{g['lost']} / +{g['gained']}"
        if g['common']:
            text+=f" · zmiana zaliczeń względem poprzedniej serii {g['delta']:+d} (n={g['common']})"
        yield text

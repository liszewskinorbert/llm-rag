"""Jawne syntetyczne dane testowe. Żadnych danych organizacji."""
from django.core.management.base import CommandError

SERVICES = ['VPN','druk sieciowy','poczta','system kadrowy','intranet','dysk sieciowy',
            'system biblioteczny','portal studenta','elektroniczny obieg dokumentów',
            'wideokonferencje','Wi-Fi','system finansowy','platforma szkoleniowa',
            'rezerwacja sal','katalog użytkowników','repozytorium kodu','monitoring',
            'archiwum','hurtownia danych','portal zgłoszeń']
NAME = 'Procedury_LAB419.txt'


def dataset():
    for i,service in enumerate(SERVICES,1):
        code = f'LAB419-{i:02}'
        team = f'Zespół {i+20}'
        time = f'{10+i*2} minut'
        priority = f'P{1+i%4}'
        channel = f'KANAŁ-{100+i}'
        backup = f'Dyżur {50+i}'
        form = f'F-{300+i}'
        text = (f'{code} • {service}\nZa usługę {service} odpowiada {team}. '
                f'Czas pierwszej reakcji wynosi {time}. Awaria zbiorowa ma priorytet {priority}. '
                f'Kanał kontaktu to {channel}. Zastępstwo pełni {backup}. '
                f'Formularz zgłoszenia to {form}. Kolejność czynności to rejestracja, diagnoza i eskalacja.')
        questions = [
            (f'Kto obsługuje usługę {service}?', team),
            (f'Jaki jest czas pierwszej reakcji dla {code}?', time),
            (f'Jaką pilność ma awaria zbiorowa usługi {service}?', priority),
            (f'Podaj kanał kontaktu dla {code}.', channel),
            (f'Kto zastępuje główny zespół dla usługi {service}?',backup),
            (f'Jaki formularz obowiązuje przy zgłaszaniu problemu {code}?',form),
            (f'Podaj zespół i czas reakcji dla {code}.',team+';'+time),
            (f'Podaj kanał kontaktu i numer formularza dla usługi {service}.',channel+';'+form),
            (f'Jaki priorytet ma awaria grupowa {code} i kto pełni zastępstwo?',priority+';'+backup),
            (f'Wymień trzy etapy obsługi zgłoszenia {code} w kolejności z procedury.', 'rejestracja;diagnoza;eskalacja')]
        yield text,questions


def demo(docs):
    doc = docs.filter(filename=NAME).first()
    if not doc or docs.count()!=1:
        raise CommandError('Demo wymaga oddzielnej bazy z jednym zaindeksowanym plikiem '+NAME)
    return [dict(q=q,terms=t,doc=doc.pk,kind='demo') for _,questions in dataset() for q,t in questions]

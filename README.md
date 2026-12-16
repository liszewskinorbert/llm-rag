# LLM-RAG 4.19.3

Polskojęzyczna baza wiedzy w Django 5.2. Użytkownik zadaje pytanie, a aplikacja wyszukuje fragmenty dostępnych mu dokumentów i pokazuje je obok odpowiedzi. Lokalny wariant korzysta z Ollama i SQLite. Opcjonalna integracja z OpenAI może przekazywać pytania i kontekst poza komputer.

## Funkcje

- Import TXT, Markdown, DOCX i PDF z warstwą tekstową, synchronizacja folderów i kolejka indeksowania.
- Wyszukiwanie hybrydowe, pamięć podręczna embeddingów i odpowiedzi, ranking fragmentów oraz cytowanie źródeł.
- Uprawnienia działowe, weryfikacja dokumentów i obsługa konfliktów w bazie wiedzy.
- Laboratorium RAG z seriami pytań, eksportem CSV i PDF oraz klasyfikacją błędów w wersji 4.19.2. Kody diagnostyczne wskazują możliwą przyczynę błędu. Wyniki warto sprawdzić w źródłach.

## Uruchomienie lokalne na Windows

Zainstaluj Python 3.11 i [Ollama](https://ollama.com/download). Uruchom Ollama i otwórz PowerShell w katalogu z plikiem manage.py. Poniższe polecenia tworzą nową instalację.

```powershell
ollama pull qwen2.5:1.5b
ollama pull qwen3-embedding:0.6b
py -3.11 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python -m pip install reportlab
& $python -c "from pathlib import Path; import secrets; open('.env','x',encoding='utf-8').write(Path('.env.example').read_text().replace('DJANGO_SECRET_KEY=', 'DJANGO_SECRET_KEY='+secrets.token_urlsafe(48)))"
& $python manage.py check
& $python manage.py migrate
& $python manage.py createsuperuser
& $python manage.py runserver 127.0.0.1:8000
```

Otwórz [aplikację](http://127.0.0.1:8000/) i zaloguj się. ReportLab służy do eksportu PDF. Polecenie tworzące konfigurację zatrzyma się, jeśli plik .env już istnieje. Przy aktualizacji zachowaj własny klucz, wykonaj kopię danych przy zatrzymanych procesach i zastosuj migracje. Kod zawiera już zmiany instalatora upgrade_4_19_2.py.

## Pierwszy test

Dodaj plik TXT z jednym zdaniem „Przegląd serwera odbywa się w środę o 17.00”. Po indeksowaniu zapytaj „Kiedy odbywa się przegląd serwera?” i porównaj odpowiedź z cytowanym fragmentem. Jeśli dokument oczekuje w kolejce, drugie okno PowerShell pozwala uruchomić jej obsługę.

```powershell
.\.venv\Scripts\python.exe manage.py process_rag_queue --limit 10
.\.venv\Scripts\python.exe manage.py test knowledge rag_accounts site_controls
.\.venv\Scripts\python.exe manage.py rag419 --help
```

## 4.19.3 · Jak ocenić samo wyszukiwanie

W panelu [Ewaluacja](http://127.0.0.1:8000/quality/) zaznacz **Tylko wyszukiwanie**, wybierz pytania naturalne i uruchom serię. Alternatywnie użyj terminala z aktywnym środowiskiem Python. Podstaw nazwę swojego aktywnego superadministratora.

```powershell
python manage.py rag419 --user admin --retrieval-only --limit 20 --preview
python manage.py rag419 --user admin --retrieval-only --limit 20 --label "Pierwszy pomiar"
```

Podgląd pokazuje pytania. Właściwy test wymaga gotowych dokumentów i lokalnego modelu embeddingów. Pomija generowanie, historię pytań i cache odpowiedzi. Wyniki pozostają w laboratorium, skąd można pobrać CSV i PDF. Aby powtórzyć serię na tym samym indeksie, użyj przycisku w panelu lub dodaj `--repeat ID` zamiast limitu, zachowując `--retrieval-only`. Opcja `--openai` jest w tym trybie wykluczona.

### Jak czytać wyniki

Każde pytanie ma jeden oznaczony dokument i opcjonalnie jeden oznaczony fragment. Pytania naturalne oraz pytania z lukami dostarczają obu oznaczeń. Tryb ręczny wymaga dokumentu. Pomijane są przypadki bez źródła i oczekiwane odmowy `@brak`. Błędy są liczone osobno i pomijane w średnich trafności.

| Miara | Interpretacja |
| --- | --- |
| Recall@1, 5, 10 | Odsetek pytań, dla których wzorzec wystąpił w pierwszych K wynikach. |
| Precision@1, 5, 10 | Liczba oznaczonych trafień podzielona przez K. Przy jednym wzorcu najwyższy wynik Precision@5 to 0,2. |
| MRR | Średnia odwrotność pozycji wzorca w pełnym rankingu zakwalifikowanych kandydatów. Brak trafienia daje zero. |
| Context Recall | Odsetek wzorców obecnych po selekcji i skróceniu kontekstu, mierzony po identyfikatorach. |
| Czas | Pomiar w ms obejmuje wyszukanie i ocenę pojedynczej próby. |

Dokumenty są liczone według pierwszego wystąpienia. Wysoki Recall@10 i niski Context Recall dla fragmentów sugerują utratę źródła przy wyborze kontekstu. Sprawdź identyfikatory w szczegółach próby. Inny fragment z równoważną treścią nie jest uznawany za oznaczone trafienie. Porównanie regresji sprawdza obecność wzorcowego fragmentu w końcowym kontekście, a gdy go nie oznaczono, obecność dokumentu.

## Dane lokalne

Bazy SQLite, katalogi media, departments i secret oraz plik .env pozostają poza repozytorium. Przed korzystaniem z chmury sprawdź konfigurację dostawcy i uprawnienia działów. Serwer deweloperski jest przeznaczony do pracy lokalnej.

[Archiwalna dokumentacja MVP](docs/MVP-1.0.md) opisuje pierwszą wersję i zawiera nieaktualne ustawienia.

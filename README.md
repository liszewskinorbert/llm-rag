# LLM-RAG 4.19.2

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

## Dane lokalne

Bazy SQLite, katalogi media, departments i secret oraz plik .env pozostają poza repozytorium. Przed korzystaniem z chmury sprawdź konfigurację dostawcy i uprawnienia działów. Serwer deweloperski jest przeznaczony do pracy lokalnej.

[Archiwalna dokumentacja MVP](docs/MVP-1.0.md) opisuje pierwszą wersję i zawiera nieaktualne ustawienia.

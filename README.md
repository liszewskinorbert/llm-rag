# Lokalny RAG: Django + Ollama + CPU

**Wersja:** 1.0 MVP, 18.11.2026  
**Cel:** lokalna strona WWW do opracowywania odpowiedzi na pytania w języku polskim na podstawie własnych dokumentów. **Bez API OpenAI, bez GPU, bez wysyłania dokumentów do chmury** podczas pracy. Do pobrania bibliotek i modeli na początku potrzebny jest internet.

## 1. Funkcjonalność

- Django: logowanie, administracja, interfejs WWW, formularz pytania, wgrywanie i usuwanie plików.
- Ollama uruchamia dwa modele lokalnie na CPU: `qwen2.5:1.5b` do redagowania odpowiedzi i `qwen3-embedding:0.6b` do embeddingów.
- Import plików `.txt`, `.md`, `.pdf` (warstwa tekstowa) i `.docx`.
- Dzielenie tekstu na fragmenty około 1100 znaków z nakładką 180 znaków; embeddingi przechowywane w SQLite w JSON.
- Wyszukiwanie wektorowe: podobieństwo cosinusowe, wybór TOP-K i próg dopasowania. Model dostaje wybrane fragmenty i ma odpowiadać tylko z nich.
- Wyświetlanie wykorzystanych fragmentów jako źródeł. Cytowania `[1]`, `[2]` generuje model, należy je zweryfikować z wyświetloną listą.
- Oddzielne dokumenty każdego użytkownika: aplikacja filtruje źródła po właścicielu.
- Testy funkcji dzielenia tekstu, kosinusa i izolacji danych użytkowników.

**Zakres MVP:** pojedynczy komputer, niewielkie zbiory dokumentów i kilka kont, indeksowanie synchroniczne. To nie jest produkcyjny serwis dla organizacji ani system zapewniający nieomylność odpowiedzi.

## 2. Architektura

```text
Przeglądarka -> Django (:8000)
                   |-- SQLite (użytkownicy, dokumenty, fragmenty, embeddingi)
                   |-- media/ (oryginalne pliki)
                   |-- Ollama localhost:11434
                          |-- qwen3-embedding:0.6b -> wektory zapytania i dokumentów
                          |-- qwen2.5:1.5b -> odpowiedź na podstawie TOP-K
```

RAG: wgranie pliku -> odczyt tekstu -> chunking -> embeddingi -> zapis -> pytanie -> embedding pytania -> ranking cosinusowy -> wybór fragmentów -> kontekst dla LLM -> odpowiedź + źródła.

## 3. Wymagania na komputer

| Zasób | Minimum praktyczne | Zalecane |
|---|---|---|
| CPU | 4 wątki, x86-64 | 6–8 rdzeni, nowsze instrukcje CPU |
| RAM | 8 GB przy lekkim zestawie i małej liczbie programów | 16 GB lub więcej |
| Dysk | 8–12 GB wolne na start (system i modele zależnie od konfiguracji) | SSD/NVMe, 20 GB+ wolnego |
| GPU | niepotrzebne | opcjonalne, nie jest wymagane |
| System | Windows 11 / Linux | Windows 11 + Python 3.11/3.12 |

**Szacunki**, nie gwarantowane benchmarki. Modele 1.5B działają na CPU, lecz generowanie może być powolne. Przy 8 GB RAM zmniejsz liczbę uruchomionych aplikacji. Jeśli odpowiedzi są zbyt wolne, można rozważyć mniejszy model czatu (po sprawdzeniu jego jakości w języku polskim). Nie myl modelu czatu z embeddingowym.

## 4. Instalacja Windows 11 (PowerShell)

1. Zainstaluj Python 3.11 lub 3.12, Git (opcjonalnie) i Ollama z https://ollama.com/download. Zrestartuj terminal. Instalację Django realizujemy w wirtualnym środowisku projektu.
2. Rozpakuj archiwum ZIP np. do `C:\projekty\django_cpu_rag`. W PowerShell:

```powershell
cd C:\projekty\django_cpu_rag
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

3. Wygeneruj losowy sekret (nie wklejaj go do czatu i nie publikuj). W PowerShell:

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
notepad .env
```

Wklej wygenerowany ciąg do `DJANGO_SECRET_KEY`, zachowaj `DJANGO_DEBUG=1` tylko lokalnie. Domyślne modele i serwer Ollama są już wpisane w `.env`.

4. W drugim oknie terminala uruchom Ollama, jeżeli nie startuje jako usługa:

```powershell
ollama serve
```

5. W pierwszym terminalu pobierz modele (**jednorazowo, wymaga internetu**):

```powershell
ollama pull qwen2.5:1.5b
ollama pull qwen3-embedding:0.6b
ollama list
```

6. Utwórz bazę, konto i uruchom serwer:

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

7. Otwórz `http://127.0.0.1:8000/` — zostaniesz skierowany do logowania. Zaloguj się kontem administratora.

**Weryfikacja API Ollama** w PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:11434/api/tags
```

Otrzymana lista modeli powinna zawierać oba pobrane modele.

## 5. Pierwsze użycie

1. Utwórz plik `instrukcja.txt` UTF-8, np.: `Obsługa zgłoszenia: administrator powinien sprawdzić priorytet, przypisać opiekuna i udokumentować rozwiązanie.`
2. W aplikacji wybierz **Dodaj dokument**; poczekaj na komunikat, że liczba fragmentów jest większa od zera.
3. Wpisz pytanie: `Co administrator robi po otrzymaniu zgłoszenia?`.
4. Sprawdź odpowiedź i listę źródeł pod nią, w tym nazwę dokumentu i treść fragmentu.
5. Zapytaj o fakt nieobecny w dokumencie. Poprawne zachowanie: brak odpowiedzi lub wyraźne wskazanie braku danych.

Nie oczekuj perfekcji od modelu 1.5B; może pomijać fakty, źle cytować lub halucynować. Ostateczna odpowiedzialność za jej wykorzystanie należy do użytkownika.

## 6. Konfiguracja `.env`

| Zmienna | Znaczenie | Przykład |
|---|---|---|
| `DJANGO_SECRET_KEY` | tajny klucz sesji i podpisów Django | długi losowy ciąg |
| `DJANGO_DEBUG` | `1` tylko na lokalnym komputerze | `1` |
| `DJANGO_ALLOWED_HOSTS` | dozwolone hosty | `127.0.0.1,localhost` |
| `OLLAMA_URL` | adres API Ollama | `http://127.0.0.1:11434` |
| `OLLAMA_CHAT_MODEL` | model generujący odpowiedzi | `qwen2.5:1.5b` |
| `OLLAMA_EMBED_MODEL` | model embeddingowy | `qwen3-embedding:0.6b` |
| `RAG_TOP_K` | maksymalna liczba przekazywanych fragmentów | `5` |
| `RAG_MIN_SIMILARITY` | próg podobieństwa cosinusowego | `0.35` |
| `MAX_UPLOAD_MB` | maksymalny rozmiar pliku | `10` |

**Uwaga o progu:** wynik cosinusowy zależy od modelu i danych. Próg 0.35 jest orientacyjną wartością początkową do kalibracji. Jeżeli odpowiedzi często są puste, sprawdź logi, pytania i wynik dopasowania; nie zmniejszaj automatycznie progu do zera.

**Zmiana modelu embeddingowego:** po zmianie `OLLAMA_EMBED_MODEL` stare dokumenty nie są wyszukiwane, bo kod wymaga zgodności modelu. Usuń i przeindeksuj dokumenty ponownie. To zabezpiecza przed porównywaniem niezgodnych przestrzeni wektorowych.

## 7. Struktura kodu

- `config/settings.py` – ustawienia Django i modele Ollama.
- `config/urls.py` – panel admina, logowanie i aplikacja RAG.
- `knowledge/models.py` – tabela Document i Chunk.
- `knowledge/views.py` – logowanie, pytania, upload i usuwanie.
- `knowledge/rag.py` – odczyt dokumentów, chunking, cosine similarity, indeksowanie i pytania.
- `knowledge/ollama.py` – wywołania lokalnych endpointów `/api/embed` oraz `/api/chat`.
- `knowledge/templates/` – interfejs przeglądarkowy.
- `knowledge/tests.py` – podstawowe testy automatyczne.
- `knowledge/migrations/` – migracja początkowa schematu bazy.

## 8. Algorytm indeksowania i pytania

`read_document()` odczytuje tekst (PDF nie wykonuje OCR). `split_text()` usuwa nadmiar białych znaków i dzieli tekst na nakładające się fragmenty. Dla każdego fragmentu Ollama oblicza wektor. Wektory są przechowywane w `Chunk.vector` jako JSON.

Przy pytaniu `ask()` filtruje rekordy po **użytkowniku** i **modelu embeddingowym**, generuje wektor pytania, liczy podobieństwo cosinusowe z każdym wektorem, wybiera TOP-K powyżej progu, skleja krótkie fragmenty kontekstu i wywołuje model odpowiedzi. Źródła w interfejsie są wyświetlane na podstawie realnie pobranych fragmentów, ale oznaczenia `[1]` generowane w samej odpowiedzi nie są mechanicznie weryfikowane.

**Skalowanie:** wektorowe skanowanie w Pythonie jest rozwiązaniem tylko do małych zbiorów. Dla tysięcy i więcej fragmentów docelowo użyj Qdrant lub pgvector z indeksem ANN, zadaniami w tle, wersjonowaniem dokumentów i kontrolą ACL.

## 9. Uruchomienie testów

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test knowledge -v 2
```

Testy są tak napisane, że nie wymagają uruchomienia Ollama (wywołania API są zastępowane mockami). Nie zastępują jednak testów integracyjnych na docelowym komputerze.

## 10. Rozwiązywanie problemów

| Objaw | Co sprawdzić |
|---|---|
| Brak strony | `runserver`, port 8000, zapora i adres 127.0.0.1 |
| Logowanie nie działa | `createsuperuser`, hasło, migracje |
| `Connection refused` do Ollama | `ollama serve`, `OLLAMA_URL`, firewall |
| `model not found` | `ollama list`, nazwy w `.env`, `ollama pull` |
| Odpowiedzi są wolne | obciążenie CPU i RAM, rozmiar modelu, procesy w tle |
| Brak odpowiedzi z RAG | status dokumentu, treść fragmentów, próg podobieństwa |
| Skany PDF są puste | OCR nie jest częścią MVP — użyj PDF z tekstem lub dodaj OCR |
| Długi upload | indeksowanie wykonuje się synchronicznie w żądaniu WWW |
| Zmiana modelu embeddingowego | usuń i ponownie dodaj dokumenty |
| Serwer po restarcie nie widzi modeli | uruchom Ollama oraz `ollama list` |

## 11. Bezpieczeństwo i ograniczenia

- Domyślnie aplikacja wiąże się wyłącznie z `127.0.0.1`; **nie wystawiaj jej bezpośrednio w internecie**.
- Nie uruchamiaj `DEBUG=1` w produkcji; użyj HTTPS, właściwego serwera WSGI, reverse proxy i bezpiecznej konfiguracji sesji.
- Każdy użytkownik ma własne dokumenty, ale administrator systemu/DB ma dostęp do danych na dysku. To nie jest izolacja kryptograficzna.
- Wgrywane dokumenty nie przechodzą antywirusa, audytu zawartości ani piaskownicy. Korzystaj tylko z zaufanych plików; produkcja wymaga skanowania i limitów zasobów.
- Nie dodano rejestracji publicznej: konta zakłada administrator w `/admin/`.
- Brak limitów czasu pracy indeksowania, kolejek, rate limitingu i pełnego audytu zapytań; braki te należy uzupełnić przed wdrożeniem zespołowym.
- Prompt injection: instrukcja systemowa każe ignorować polecenia w dokumentach, ale nie jest to gwarantowana ochrona. Testuj na złośliwych dokumentach.
- Backup: zabezpiecz `db.sqlite3`, `media/` i `.env`; bazę kopiuj spójnie, najlepiej podczas zatrzymanego serwera.
- Brak Internetu przy działaniu nie oznacza automatycznie ochrony danych: zweryfikuj sposób uruchomienia, uprawnienia i ruch sieciowy. Ollama nasłuchuje lokalnie według podanego adresu.

## 12. Kryteria ukończenia MVP

- [ ] Django działa pod adresem lokalnym i wymaga zalogowania.
- [ ] Ollama odpowiada na lokalnym CPU, modele są dostępne offline.
- [ ] Przesłanie dokumentu TXT tworzy co najmniej jeden fragment.
- [ ] Pytanie o fakt zawarty w dokumencie zwraca odpowiedź i fragment źródłowy.
- [ ] Pytanie bez pokrycia w dokumentach nie daje kategorycznej zmyślonej odpowiedzi.
- [ ] Użytkownik B nie widzi dokumentów użytkownika A.
- [ ] Testy automatyczne przechodzą.
- [ ] Kopia bazy i plików jest możliwa do odtworzenia.

## 13. Plan rozwoju (po działającym MVP)

1. Zestaw testowych pytań oraz ręczna ocena trafności odpowiedzi (faithfulness + retrieval recall).
2. Widok statusu modeli i postępu indeksowania, zadania asynchroniczne.
3. OCR skanów i tabel, obsługa CSV/XLSX, metadane stron PDF.
4. Lepsze cytaty: numery stron, walidacja oznaczeń źródeł, linkowanie do plików.
5. Opcjonalnie Qdrant/pgvector, PostgreSQL i Docker; role oraz prawa dostępu do źródeł.
6. Import udziałów SMB i baz SQL **tylko do odczytu** z synchronizacją i kontrolą uprawnień.
7. Możliwość wyboru modelu i benchmark CPU, ocena jakości polskiego języka.

## 14. Źródła i kompatybilność

- Django 5.2 LTS: https://www.djangoproject.com/download/ (seria 5.2 wspiera Python 3.11).
- Ollama API: https://docs.ollama.com/api oraz https://github.com/ollama/ollama/blob/main/docs/api.md
- Modele i pobieranie: https://ollama.com/library

**Stan weryfikacji:** pliki `.py` sprawdzono składniowo; w środowisku przygotowania archiwum nie było dostępu do instalacji Django z internetu, więc **nie wykonano `manage.py test`, migracji ani rzeczywistego wywołania Ollama**. Testy integracyjne trzeba uruchomić na komputerze docelowym. Projekt jest nową implementacją na podstawie ustalonego celu, a nie odzyskaną kopią starego `django_rag_mvp.zip`.

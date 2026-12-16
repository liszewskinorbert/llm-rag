# LLM-RAG 4.19.5.4

Polskojęzyczna baza wiedzy w Django 5.2. Użytkownik zadaje pytanie, a aplikacja wyszukuje fragmenty dostępnych mu dokumentów i pokazuje je obok odpowiedzi. Lokalny wariant korzysta z Ollama i SQLite. Opcjonalna integracja z OpenAI może przekazywać pytania i kontekst poza komputer.

## Funkcje

- Import TXT, Markdown, DOCX i PDF z warstwą tekstową, synchronizacja folderów i kolejka indeksowania.
- Wyszukiwanie hybrydowe, pamięć podręczna embeddingów i odpowiedzi, ranking fragmentów oraz cytowanie źródeł.
- Uprawnienia działowe, weryfikacja dokumentów i obsługa konfliktów w bazie wiedzy.
- Laboratorium RAG z seriami pytań, eksportem CSV i PDF oraz klasyfikacją błędów. Kody diagnostyczne wskazują możliwą przyczynę błędu. Wyniki warto sprawdzić w źródłach.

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

## Jak ocenić samo wyszukiwanie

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

## Morfeusz 2 i odporność językowa

W głównym środowisku Django możesz zainstalować Morfeusza 2. Aplikacja automatycznie wykorzysta słownik SGJP do dodatkowego dopasowania odmienionych wyrazów w BM25 z wagą 0,35. Po instalacji uruchom ponownie procesy Django. Ponowne indeksowanie dokumentów nie jest potrzebne.

```powershell
python -m pip install --only-binary=:all: -r requirements-morfeusz2.txt
python manage.py morfeusz_check
```

Bez biblioteki działa dotychczasowe wyszukiwanie. Aby wyłączyć lematyzację globalnie, ustaw `RAG_MORFEUSZ2=0` w pliku `.env` i zrestartuj aplikację. Przełącznik `--morfeusz on` lub `--morfeusz off` dotyczy jednej serii.

W panelu ewaluacji wybierz **Odporność językowa** i zaznacz **Tylko wyszukiwanie**. Limit dotyczy maksymalnie 20 pytań bazowych. Dla pełnego zestawu HelpDesk generator przygotowuje 20 oryginałów i 133 warianty. Liczba wariantów zależy od pytań. Ręcznie przygotowane parafrazy dotyczą rozpoznanych pytań HelpDesk. Każdy wariant zachowuje wzorzec i źródło pytania bazowego.

Aby porównać obie konfiguracje w terminalu, podstaw nazwę superadministratora. Najpierw obejrzyj pytania i uruchom serię bez lematyzacji.

```powershell
python manage.py rag419 --user admin --retrieval-only --robustness --limit 20 --preview
python manage.py rag419 --user admin --retrieval-only --robustness --limit 20 --morfeusz off --label "Odporność OFF"
```

W kolejnym poleceniu zastąp 11 numerem właśnie utworzonej serii. Opcja `--repeat` odtwarza gotowy zestaw na tym samym indeksie. Pomiń `--robustness`, ponieważ warianty są już zapisane.

```powershell
python manage.py rag419 --user admin --retrieval-only --repeat 11 --morfeusz on --label "Odporność ON"
```

Panel pokazuje dla każdej kategorii odsetek zaliczeń, trafienia na pierwszym miejscu, średni czas, błędy i zmiany względem oryginału. W trybie wyszukiwania zaliczenie oznacza obecność wzorcowego fragmentu lub dokumentu w końcowym kontekście.

## Opcjonalna weryfikacja rankingu przez Ranx

W aktywnym środowisku Django zainstaluj Ranx. Zastąp 3 numerem ukończonej serii wyszukiwania. Polecenie przelicza zapisany ranking TOP 10 bez wywoływania modelu.

```powershell
python -m pip install ranx==0.3.21
python manage.py rag419 --user admin --score-run 3 --ranx
```

MAP@k przy jednym oznaczonym źródle odpowiada MRR@k. nDCG@k uwzględnia pozycję źródła z mniejszą karą za dalsze miejsca. Panel pokazuje też zmiany między seriami dla wspólnych prób bez błędów.

## Pełna seria i ocena DeepEval

Włącz panel ewaluacji i uruchom test jako aktywny superadministrator. Panel pokazuje pierwszą odpowiedź modelu, wynik po korektach, wymagane frazy i przyczyny użycia cytatu zastępczego. Seria zapisuje pytania, odpowiedzi i kontekst w lokalnej bazie.

```powershell
python manage.py rag419 --user admin --limit 20 --label "Test lokalny"
```

DeepEval jest opcjonalny. W katalogu projektu utwórz oddzielne środowisko. Pozostaw aktywne główne środowisko Django. Zastąp 8 numerem ukończonej serii z generowaniem i wybierz lokalnego sędziego z listy modeli Ollamy. Użycie tego samego modelu do generowania i oceny może zniekształcać wyniki.

```powershell
python -m venv .venv-deepeval
.\.venv-deepeval\Scripts\python.exe -m pip install -r requirements-deepeval.txt
ollama list
python manage.py rag419 --user admin --deepeval 8 --judge qwen2.5:1.5b --limit 2
```

Na Linuksie instaluj zależności przez `.venv-deepeval/bin/python`. Proces oceny używa lokalnej Ollamy na porcie 11434. Domyślnie mierzy trafność odpowiedzi (Answer Relevancy) i zgodność z kontekstem (Faithfulness). Próg zaliczenia wynosi 70%. Oceny sędziego wymagają weryfikacji przez człowieka.

- Usuń `--limit 2`, aby kontynuować serię. Dodaj `--preview`, aby sprawdzić zakres bez wywoływania modelu.
- Opcja `--retry-errors` ponawia brakujące pomiary dla tego samego modelu, profilu i progu. Prawidłowo zmierzone 0% pozostaje wynikiem.
- Użyj `--case-no 5 --rescore`, aby ponownie ocenić wybraną próbę i obejrzeć stwierdzenia oraz decyzje w panelu. Poprzedni wynik pozostaje w historii.
- Opcja `--full-metrics` dodaje Hallucination oraz, gdy dostępny jest wzorzec, Contextual Precision, Contextual Recall i G-Eval. Dla Hallucination lepszy jest niższy wynik.

## Dane lokalne

Bazy SQLite, katalogi media, departments i secret oraz plik .env pozostają poza repozytorium. Przed korzystaniem z chmury sprawdź konfigurację dostawcy i uprawnienia działów. Serwer deweloperski jest przeznaczony do pracy lokalnej.

[Archiwalna dokumentacja MVP](docs/MVP-1.0.md) opisuje pierwszą wersję i zawiera nieaktualne ustawienia.

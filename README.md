# LLM-RAG 4.20.1

Polskojęzyczna baza wiedzy w Django 5.2. **Do dodania pierwszego dokumentu i znalezienia informacji wystarczy Python 3.11.** Możesz też uruchomić gotową konfigurację Dockera. Modele AI są opcjonalne w instalacji lokalnej.

[Instrukcja importu i konfiguracji](docs/4.20.md) · [Radeon R9 290](docs/radeon.md) · [Uruchomienie w Dockerze](#docker) · [Weryfikacja jakości](#jak-ocenić-samo-wyszukiwanie)

## Pierwszy dokument

1. Wybierz **Dokumenty**. Przeciągnij PDF, DOCX, TXT, MD, CSV lub XLSX albo wybierz **Wklej tekst**. Wpisz tytuł „Dyżury IT” oraz treść „Przegląd serwera odbywa się w środę o 17.00.”.
2. Wybierz dział i kliknij **Przejdź do podglądu**. Sprawdź treść, ewentualnie użyj **Popraw tekst**. Wybierz **Wyszukiwanie tekstowe**, potwierdź udostępnienie i kliknij **Zatwierdź i indeksuj**.
3. Po zmianie stanu na **Gotowy** kliknij **Szukaj**, wpisz `przeglad serwera` i naciśnij Ctrl + Enter. Kliknięcie wyniku otwiera źródło w miejscu dopasowania.

Jeśli dział wymaga analizy OpenAI, aplikacja wyświetli osobny etap weryfikacji. Przed przekazaniem treści do usługi trzeba wyrazić zgodę. Administrator może też ustawić indeksowanie według zewnętrznego harmonogramu.

## Uruchomienie lokalne

Otwórz terminal w katalogu z plikiem `manage.py`. Utwórz i aktywuj środowisko Pythona 3.11.

**Windows PowerShell**

~~~powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
~~~

**Linux i macOS**

~~~bash
python3.11 -m venv .venv
source .venv/bin/activate
~~~

Dalsze kroki są wspólne. Jeśli PowerShell nie pozwala aktywować środowiska, w każdym poleceniu użyj `.\.venv\Scripts\python.exe` w miejsce `python`.

~~~console
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
~~~

Otwórz [aplikację](http://127.0.0.1:8000/) i zaloguj się. Superadministrator ma dostęp do wszystkich działów. Zwykłym użytkownikom przypisz grupy w [administracji](http://127.0.0.1:8000/admin/). W instalacji bez jawnego `DJANGO_SECRET_KEY` aplikacja utworzy trwały, losowy klucz w `secret/django.key`. Do zmiany ustawień skopiuj `.env.example` do `.env` i zrestartuj serwer.

**Aktualizacja z 4.19** wymaga kopii zapasowej, zachowania ustawień i wykonania migracji. [Opis aktualizacji](docs/4.20.md#aktualizacja-i-kopia-zapasowa) uwzględnia wcześniejsze klucze i kolejkę. Historyczne instalatory poprawek są zbędne.

## Docker

Zainstaluj Docker z Compose v2. W terminalu otwartym w katalogu projektu uruchom poniższe polecenia. Przy pierwszym starcie aplikacja tworzy bazę w trwałym wolumenie. Polecenie tworzące administratora wykonaj tylko raz.

~~~console
docker compose up --build -d --wait
docker compose exec app python manage.py createsuperuser
~~~

Aplikacja jest dostępna na [127.0.0.1:8000](http://127.0.0.1:8000/). Polecenie `docker compose down` zatrzymuje usługę i zachowuje dane. Wariant podstawowy używa SQLite i wyszukiwania tekstowego. Opcjonalny [PostgreSQL i OCR](docs/4.20.md#docker-z-postgresql-i-ocr) można włączyć dla nowej instalacji. Kontener ma własny adres lokalny. Możesz dodać [Ollamę w tym samym środowisku sieciowym](docs/radeon.md#docker-na-linuksie). Przy pracy na CPU wystarczy uruchomić `docker compose -f compose.yaml -f compose.ollama.yaml up --build -d --wait`. Wariant dla Radeona na Linuksie korzysta dodatkowo z `compose.radeon.yaml`.

## Pytania do AI

Do pracy z generowaniem odpowiedzi zainstaluj [Ollamę](https://ollama.com/download) w tym samym systemie, w którym działa Django. Przy ustawieniach domyślnych pobierz oba modele.

~~~console
ollama pull qwen2.5:1.5b
ollama pull qwen3-embedding:0.6b
ollama list
~~~

W zakładce **Dokumenty** rozwiń **Stan lokalnych modeli AI**. Przy gotowym pliku tekstowym otwórz menu **•••** i wybierz **Dodaj indeks AI**. Po zakończeniu kliknij **Zapytaj** i porównaj odpowiedź z cytowanym fragmentem. Jeśli tworzenie indeksu AI się nie uda, wcześniej opublikowany indeks tekstowy pozostanie dostępny.

## AMD Radeon R9 290

W instalacji lokalnej ustaw `RAG_GPU_PROFILE=r9_290` w pliku `.env` obok `manage.py`. W aktywnym środowisku Pythona wykonaj poniższe polecenia i uruchom ponownie aplikację.

~~~console
python -m pip install --only-binary=:all: -r requirements-radeon.txt
python manage.py radeon
~~~

OpenCL przyspiesza porównywanie wektorów, jeśli sterownik wykrywa kartę i test obliczeń się powiedzie. Czas na swoim komputerze zmierz przez `python manage.py radeon --benchmark`. **Modele Ollamy wymagają osobnego uruchomienia z eksperymentalną obsługą Vulkan**. [Instrukcja dla Windows i Linuksa](docs/radeon.md) opisuje start, test pamięci karty i powrót do CPU.

## Sprawdzenie instalacji

~~~console
python manage.py check
python manage.py test knowledge rag_accounts site_controls --noinput
python benchmark_text.py
python manage.py rag419 --help
~~~

`benchmark_text.py` sam tworzy tymczasową bazę z 2000 sztucznych fragmentów. Podaje czas pierwszego wyszukiwania i medianę kolejnych pięciu zapytań. Działa bez połączenia z modelem. Wyniki zależą od sprzętu i słownika językowego.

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

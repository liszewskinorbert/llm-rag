# AMD Radeon R9 290 w LLM-RAG

Profil jest opcjonalny. Możesz włączyć samo porównywanie wektorów na GPU i pozostawić modele na CPU. Jeśli sterownik i wersja Ollamy obsługują Vulkan, możesz także przenieść część modelu na kartę. Włączenie profilu przy zachowaniu modelu embeddingów nie wymaga ponownego indeksowania dokumentów.

| Czynność | Kiedy działa na karcie | Jak ją sprawdzić |
| --- | --- | --- |
| Porównywanie wektorów w wyszukiwaniu i analizie podobnych dokumentów | OpenCL 1.2 lub nowsze, wykryta karta AMD, poprawny test obliczeń i dostatecznie dużo par | `python manage.py radeon --benchmark` oraz **Jak powstała odpowiedź** pod świeżą odpowiedzią |
| Tworzenie embeddingów przy indeksowaniu i pytaniach | Ollama z działającą obsługą GPU | `python manage.py radeon --probe`, wiersz **Indeksowanie** |
| Generowanie odpowiedzi | Ollama z działającą obsługą GPU | To samo polecenie, wiersz **Odpowiedzi** |
| Odczyt plików, OCR, słownik i wyszukiwanie tekstowe | Pozostają na CPU | Działają również bez obu bibliotek GPU |

R9 290 (Hawaii) to starsza karta GCN. Profil nie wymaga ROCm. Dostępność [eksperymentalnej obsługi Vulkan w Ollamie](https://docs.ollama.com/gpu) zależy od systemu, sterownika oraz bibliotek dołączonych do konkretnej wersji programu. Samo ustawienie liczby warstw nie potwierdza użycia karty.

## 1. Włącz profil w instalacji lokalnej

Na Windows użyj 64-bitowego Pythona 3.11 i zgodnego z kartą sterownika AMD z OpenCL. Na Linuksie sprawdź, czy system udostępnia OpenCL dla karty. Przy Mesa przydatne są Rusticl, pakiet `mesa-opencl-icd` oraz dostęp do urządzenia `/dev/dri/renderD*`. Narzędzie `clinfo -l` pokazuje widoczne platformy i urządzenia. Jeśli korzystasz z Rusticl, może być potrzebne ustawienie `RUSTICL_ENABLE=radeonsi` w środowisku aplikacji.

Po [instalacji aplikacji](../README.md#uruchomienie-lokalne) otwórz plik `.env` obok `manage.py`. Jeśli go nie ma, utwórz go na podstawie `.env.example`. Zachowaj istniejące ustawienia i dodaj jeden wiersz.

~~~ini
RAG_GPU_PROFILE=r9_290
~~~

Aktywuj środowisko Pythona i uruchom polecenia w katalogu projektu. Instalacja pakietów jest potrzebna do porównań OpenCL. Do samego uruchomienia Ollamy z Vulkan możesz ją pominąć.

~~~console
python -m pip install --only-binary=:all: -r requirements-radeon.txt
python manage.py radeon
python manage.py radeon --benchmark
~~~

- **Test OpenCL OK** oznacza, że sterownik skompilował i wykonał obliczenia kontrolne. Polecenie pokazuje nazwę zwróconą przez sterownik i wielkość pamięci. Nazwa „R9 200 Series” może dotyczyć kilku modeli. Zweryfikuj kartę w ustawieniach systemu.
- **Porównywanie wektorów na CPU** oznacza, że aplikacja może działać dalej. Brak sterownika lub zgodnej karty zatrzymuje sam pomiar. Gdy karta ma inną nazwę, wpisz w `RAG_OPENCL_DEVICE` charakterystyczną część nazwy urządzenia AMD, którą podaje program. Przy kilku pasujących kartach automatyczny wybór jest wyłączony.
- Pomiar porównuje mediany z trzech prób dla 256 par po 1024 liczby. Obejmuje kopiowanie wektorów. Nie otwiera dokumentów ani nie wywołuje modelu. Różnica wyników powyżej `0.00001` powoduje błąd testu. Jeśli GPU jest wolniejsze, możesz podnieść próg albo wyłączyć OpenCL.

Po zmianie `.env` uruchom ponownie Django i procesy kolejki. Pojedynczy dokument może być za krótki, żeby przekroczyć domyślny próg 64 porównań. Do sprawdzenia małej bazy ustaw tymczasowo `RAG_OPENCL_MIN_PAIRS=1`. Zadaj nowe pytanie o dokument z indeksem AI. Odpowiedź z pamięci podręcznej pomija liczenie podobieństwa.

## 2. Uruchom modele na karcie

Sprawdź, czy [Ollama](https://ollama.com/download) działa i czy `ollama list` zawiera modele wybrane w administracji. Przy ustawieniach domyślnych wystarczą dwa nieduże modele. Pobierz brakujące pliki przed rozpoczęciem testu.

~~~console
ollama pull qwen2.5:1.5b
ollama pull qwen3-embedding:0.6b
~~~

Zakończ dotychczasową instancję Ollamy. Na Windows możesz użyć opcji wyjścia w zasobniku systemowym. Na Linuksie sprawdź, czy Ollama uruchomiona jako usługa korzysta z tego samego katalogu modeli co konto uruchamiające aplikację. W razie potrzeby wskaż w `OLLAMA_MODELS` katalog, do którego masz dostęp. Program nie wyłącza innych procesów ani nie zmienia sterowników.

**Pierwszy terminal** pozostaw otwarty.

~~~console
python manage.py radeon --serve
~~~

Polecenie uruchamia `ollama serve` z `OLLAMA_VULKAN=1`, wyłącza funkcje chmurowe Ollamy i ogranicza ją do jednego załadowanego modelu oraz jednego równoległego żądania. Serwer nasłuchuje na `127.0.0.1:11434`. Jeśli w komputerze jest kilka kart, po sprawdzeniu ich numerów w logu Ollamy możesz podać np. `--serve --device 0`. Numer Vulkan i nazwa OpenCL są odrębnymi ustawieniami.

**Drugi terminal** otwórz z aktywnym środowiskiem Pythona.

~~~console
python manage.py radeon --probe
python manage.py runserver 127.0.0.1:8000
~~~

Test wysyła wyłącznie krótkie, stałe dane do lokalnej Ollamy. Próbuje kolejno obu modeli, prosi o utrzymanie każdego w pamięci przez 30 sekund i odczytuje przydział VRAM bezpośrednio po wywołaniu. Ogranicza odpowiedź do 24 tokenów.

- **GPU · … MiB VRAM** oznacza, że Ollama zgłasza zajęcie pamięci GPU przez dany model. Przy kilku kartach sprawdź nazwę urządzenia w logu serwera. `ollama ps` pokazuje też podział między procesor i GPU.
- **CPU · 0 MiB VRAM** oznacza, że model działa na procesorze. Sprawdź, czy log serwera wykrywa urządzenie Vulkan i czy systemowe `vulkaninfo --summary` wymienia Radeona. Starszy sterownik może zapewniać wyłącznie obsługę OpenCL.
- **Model poza pamięcią** oznacza, że model nie był ostatnio używany lub ustąpił miejsca drugiemu. Po przełączeniu między embeddingami i czatem to normalne. **Brak danych o pamięci** oznacza brak wiarygodnych danych z `/api/ps`.

W aplikacji otwórz **Dokumenty → Stan lokalnych modeli AI**. Po zadaniu pytania wybierz **Sprawdź ponownie**. Panel odczytuje stan z Ollamy i test OpenCL bez wysyłania treści dokumentów.

## 3. Ustawienia i powrót do CPU

| Zmienna w `.env` | Domyślnie po włączeniu profilu | Zastosowanie |
| --- | --- | --- |
| `RAG_OLLAMA_GPU_LAYERS` | `12` | Liczba warstw żądana dla obu modeli. Przy braku pamięci spróbuj `6`, a dla CPU wpisz `0`. Dopuszczalne wartości to 0–256. |
| `RAG_RADEON_OPENCL` | `1` | Wartość `0` wyłącza OpenCL niezależnie od Ollamy. |
| `RAG_OPENCL_MIN_PAIRS` | `64` | Minimalna liczba par wektorów do przekazania na GPU. |
| `RAG_OPENCL_DEVICE` | pusta | Opcjonalny fragment nazwy jednej karty AMD, np. `Hawaii`. |

Dla czatu profil proponuje `num_batch=128`. Przy indeksowaniu Ollama samodzielnie dobiera ten parametr, ponieważ część wersji traktuje go jak limit długości wejścia. Aplikacja żąda pełnego tekstu przez `truncate=false`. Jeśli lokalny model odrzuci zbyt długi fragment, aplikacja próbuje podzielić go na 2, 4, 8 lub 16 części. Wektory części łączy średnią ważoną długością tekstu i normalizuje. Cytat i pozycja w źródle pozostają bez zmian. Gdy limit jest nadal za mały, indeksowanie zgłasza błąd.

Jawne ustawienia `num_gpu` i `num_batch` z administracji mają pierwszeństwo, osobno dla czatu i embeddingów. Dla karty z 4 GB zacznij od kontekstu 2048 tokenów i niedużego modelu. W razie jawnego błędu pamięci GPU lub Vulkan aplikacja podejmuje jedną próbę na CPU. Awaria OpenCL podczas liczenia powoduje ponowne obliczenie całego wyniku na CPU i wyłączenie sterownika w danym procesie do restartu.

Żeby pozostawić modele na CPU i używać Radeona wyłącznie do porównań, ustaw `RAG_OLLAMA_GPU_LAYERS=0` i sprawdź ustawienia administratora. Aby wrócić do wcześniejszego działania, usuń `RAG_GPU_PROFILE`, zatrzymaj serwer uruchomiony przez `--serve` klawiszami Ctrl+C, przywróć zwykłą Ollamę oraz uruchom ponownie aplikację i kolejkę.

## Docker na Linuksie

Wariant z kartą wymaga działającego na hoście sterownika jądra i dostępnego urządzenia renderującego. W tradycyjnym środowisku Windows z R9 290 zalecana jest instalacja lokalna. Podstawowa konfiguracja Compose pozostaje lekka i nie wymaga karty.

1. Ustal, który węzeł odpowiada karcie AMD. Porównaj `ls -l /dev/dri/by-path` z wynikiem `lspci -nn`. W poniższych poleceniach zastąp `renderD128` właściwym numerem.
2. Ustaw zmienne w powłoce lub zapisz ich wartości w `.env`. Numer grupy należy odczytać z własnego systemu. W pliku `.env` wpisz sam numer, bez wywołania `stat`.
3. Uruchom aplikację i lokalną Ollamę. Pierwsze pobranie obrazu i modeli może wymagać kilku GB miejsca oraz dostępu do Internetu.

~~~bash
export RAG_RENDER_DEVICE=/dev/dri/renderD128
export RAG_RENDER_GID="$(stat -c %g "$RAG_RENDER_DEVICE")"
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.radeon.yaml up --build -d --wait
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.radeon.yaml exec ollama ollama pull qwen2.5:1.5b
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.radeon.yaml exec ollama ollama pull qwen3-embedding:0.6b
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.radeon.yaml exec app python manage.py radeon --probe
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.radeon.yaml exec app python manage.py radeon --benchmark
~~~

W nowej instalacji utwórz konto administratora zgodnie z [instrukcją Dockera](../README.md#docker). Przy istniejącej bazie PostgreSQL zachowaj również `-f compose.postgres.yaml` zaraz po `-f compose.yaml` oraz dotychczasową nazwę projektu Compose.

Kontenery korzystają ze wspólnej przestrzeni sieciowej. API modelu pozostaje dostępne pod adresem lokalnym wewnątrz tej przestrzeni. Zestaw udostępnia tylko wskazane urządzenie renderujące, bez trybu uprzywilejowanego. Aplikacja używa Mesa Rusticl. Ollama musi zawierać biblioteki Vulkan i właściwy sterownik. Po uruchomieniu sprawdź komunikaty przez `docker compose -f compose.yaml -f compose.ollama.yaml -f compose.radeon.yaml logs ollama`.

Jeśli system nie ma urządzenia renderującego, Docker nie uruchomi kontenera z żądaniem przekazania tego urządzenia. Aby korzystać z lokalnych modeli na CPU, pomiń `-f compose.radeon.yaml` we wszystkich poleceniach, ponownie zbuduj obraz aplikacji i sprawdź `ollama ps` w usłudze `ollama`. W obu wariantach modele pozostają w wolumenie `ollama_models`. Polecenie `down` bez `-v` zachowuje dane.

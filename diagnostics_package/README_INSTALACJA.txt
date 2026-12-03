Django RAG v4.14.4 — kompletna diagnostyka etapów

CO ZAWIERA PACZKA
knowledge/rag.py                         zmodyfikowany kod wyszukiwania i generowania
knowledge/rag_timing.py                  osobny moduł pomiarów
knowledge/templates/knowledge/_rag_timing.html  fragment interfejsu HTML
install_diagnostics.py                  automatyczny instalator z backupem
views_original_reference.py              kopia otrzymanego views.py; NIE WYMAGA PODMIANY
 tests/test_rag_timing.py                testy narzędzia pomiarowego

INSTALACJA (PowerShell w katalogu cpu_rag)
1. Rozpakuj ZIP do osobnego katalogu (np. katalog diagnostics_package obok manage.py).
2. Sprawdź operacje bez dokonywania zmian:
   python .\diagnostics_package\install_diagnostics.py --project-root . --dry-run
3. Zainstaluj:
   python .\diagnostics_package\install_diagnostics.py --project-root .
4. Kontrola:
   python -m py_compile .\knowledge\rag.py .\knowledge\rag_timing.py
   python manage.py check
5. Uruchom serwer i zadaj NOWE pytanie, aby uniknąć trafienia w cache.

WAŻNE
- Istniejący views.py przekazuje już diagnostics w home(). Jego podmiana nie jest potrzebna.
- Instalator sam modyfikuje home.html, jeżeli znajdzie dokładnie jeden nagłówek
  „Diagnostyka RAG” zakończony </hN> w tej samej linii.
- W innym układzie szablonu instalator BEZPIECZNIE przerywa przed zapisem.
  Wówczas wystarczy przesłać home.html i poprawimy jego dokładną wersję.
- Nie podmieniaj ranking.py: zainstalowana v4.14.4 pozostaje bez zmian.
- Bez migracji bazy danych, bez ponownego indeksowania dokumentów.
- Pomiar `db_fetch_ms` obejmuje ORM i materializację rekordów, a nie wyłącznie czas PostgreSQL.
- Pomiar embeddingu obejmuje obliczenia oraz komunikację HTTP, jeśli występuje.
- Czasy szczegółowe są pokazane dla bieżącego pytania; nie są zachowywane w historii zapytań.
- Na odpowiedziach z cache etapy nie są uruchamiane ponownie.

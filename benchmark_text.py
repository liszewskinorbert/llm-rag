"""Repeatable local text-search benchmark using only synthetic data and a temporary SQLite DB."""

import os
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter


def benchmark():
    from django.contrib.auth.models import Group, User

    from knowledge.models import Chunk, Document
    from knowledge.morphology import state
    from knowledge.text_search import search_text

    user = User.objects.create_user(username="bench")
    group = Group.objects.get(name="IT")
    user.groups.add(group)
    for i in range(50):
        doc = Document.objects.create(
            owner=user,
            department=group,
            filename=f"Instrukcja {i:03}.txt",
            status="ready",
            index_mode="text",
            chunk_count=40,
        )
        chunks = []
        for j in range(40):
            rows = [
                f"Wiersz {n + 1} · Sprawa: HD-{i:02}-{j:02}-{n} | Sprzęt: komputer przenośny"
                " | Termin: 10.11.2026 | Kategoria: naprawa sprzętu"
                for n in range(10)
            ]
            if j == 3:
                rows.append(f"Przegląd serwera Wrocław {i} o 17.00")
            chunks.append(Chunk(document=doc, position=j, text="\n".join(rows), vector=[]))
        Chunk.objects.bulk_create(chunks)

    print(f"SQLite · 50 dokumentów · {Chunk.objects.count()} fragmentów · {state()[1]}")
    cases = (
        ("naprawa sprzętu", 20),
        ("Kiedy będzie przegląd serwera?", 20),
        ("HD-04-15-6", 1),
        ("przeglad serwera", 20),
        ("Kiedy odbędzie się przegląd urządzenia?", 20),
        ("nieistniejący", 0),
    )
    times = []
    for query, expected in cases:
        start = perf_counter()
        found = search_text(user, query)
        times.append((perf_counter() - start) * 1000)
        if len(found) != expected or (expected == 1 and query not in found[0]["chunk"].text):
            raise RuntimeError(f"Błędne dopasowanie dla „{query}”")
        print(f"{times[-1]:7.1f} ms · wyniki {len(found):2d} · {query}")
    print(f"Pierwsze zapytanie {times[0]:.1f} ms · mediana kolejnych pięciu {median(times[1:]):.1f} ms")


def main():
    import django
    from django.core.management import call_command
    from django.db import connections

    with TemporaryDirectory() as root:
        # Force isolation before loading settings, even if the user's .env points at PostgreSQL.
        os.environ.update(DJANGO_SETTINGS_MODULE="config.settings", RAG_DATA_DIR=root, RAG_DB_ENGINE="sqlite")
        django.setup()
        try:
            call_command("migrate", interactive=False, verbosity=0)
            benchmark()
        finally:
            connections.close_all()


if __name__ == "__main__":
    main()

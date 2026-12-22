"""Import named columns from an offline SQLite snapshot in the department's source directory."""

from contextlib import closing
from itertools import chain
from pathlib import Path
import re
import sqlite3

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from knowledge.department_acl import DEPARTMENTS, department_root
from knowledge.document_import import ImportProblem, import_file
from knowledge.ingestion import MAX_DOCUMENT_CHARS
from knowledge.tabular import MAX_CELLS, MAX_COLUMNS, MAX_ROWS, format_rows


def _snapshot(group, name):
    relative = Path(name)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or relative.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}
    ):
        raise CommandError("Wskaż względną ścieżkę do kopii SQLite w katalogu działu.")
    path = department_root(group) / relative
    if not path.is_file() or path.resolve(strict=True) != path or path.stat().st_nlink != 1:
        raise CommandError("Wskaż zwykły plik w katalogu działu bez dowiązań.")
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")):
        raise CommandError("Użyj spójnej, zamkniętej kopii SQLite bez plików dziennika.")
    return path


def _read_table(path, table, columns):
    if (
        not 1 <= len(columns) <= MAX_COLUMNS
        or len(set(columns)) != len(columns)
        or table.lower().startswith("sqlite_")
        or any(not re.fullmatch(r"[^\W\d]\w{0,62}", name) for name in (table, *columns))
    ):
        raise CommandError(
            "Podaj nazwę tabeli i od 1 do 100 różnych nazw kolumn złożonych z liter, cyfr i podkreśleń."
        )
    # No user SQL or live databases. immutable also prevents lock and journal writes.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_DOCUMENT_CHARS * 4)
        if not any(row[:3] == ("main", table, "table") for row in db.execute("PRAGMA table_list")):
            raise CommandError("Podaj istniejącą, zwykłą tabelę. Widoki i tabele wirtualne są wykluczone.")
        allowed = {r[1] for r in db.execute(f'PRAGMA main.table_xinfo("{table}")') if r[6] == 0}
        if not set(columns).issubset(allowed):
            raise CommandError("Sprawdź nazwy kolumn. Pomijamy kolumny ukryte i generowane.")
        fields = ", ".join(f'"{name}"' for name in columns)
        rows = db.execute(f'SELECT {fields} FROM main."{table}" LIMIT ?', (MAX_ROWS,))

        def data():
            for record in rows:
                if any(isinstance(value, bytes) for value in record):
                    raise CommandError("Wybrano dane binarne. Wskaż tylko kolumny tekstowe i liczbowe.")
                yield record

        text = format_rows(chain([columns], data()), {"chars": MAX_DOCUMENT_CHARS, "cells": MAX_CELLS})
    if not text:
        raise CommandError("Tabela nie zawiera danych w wybranych kolumnach.")
    return text


class Command(BaseCommand):
    help = "Odczytuje wskazane kolumny z kopii SQLite i tworzy szkic dokumentu do zatwierdzenia."

    def add_arguments(self, parser):
        parser.add_argument("--user", required=True, help="Nazwa aktywnego superadministratora.")
        parser.add_argument("--department", required=True, choices=tuple(DEPARTMENTS))
        parser.add_argument("--database", required=True, help="Plik kopii w katalogu działu.")
        parser.add_argument("--table", required=True)
        parser.add_argument("--columns", nargs="+", required=True, help="Jawna lista kolumn.")
        parser.add_argument("--preview", action="store_true", help="Sprawdź odczyt bez dodawania dokumentu.")

    def handle(self, *args, **opts):
        admin = (
            get_user_model().objects.filter(username=opts["user"], is_active=True, is_superuser=True).first()
        )
        if not admin:
            raise CommandError("Import tabel wymaga aktywnego superadministratora.")
        group = Group.objects.get(name=opts["department"])
        table = opts["table"]
        try:
            path = _snapshot(group, opts["database"])
            text = _read_table(path, table, opts["columns"])
            body = f"## {table}\n{text}"
            if len(body) > MAX_DOCUMENT_CHARS:
                raise CommandError("Zmniejsz zakres danych w kopii źródłowej.")
            if opts["preview"]:
                self.stdout.write(
                    f"Podgląd · dział {group.name} · tabela {table} · wiersze {len(text.splitlines())}"
                )
                return
            file = SimpleUploadedFile(f"{path.stem}-{table}.md", body.encode(), content_type="text/markdown")
            doc, created = import_file(admin, group, file)
        except (ImportProblem, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        except (OSError, sqlite3.Error) as exc:
            raise CommandError(
                "Nie można odczytać kopii SQLite lub zapisać dokumentu. Sprawdź plik i uprawnienia."
            ) from exc
        url = (
            reverse("review_document", args=[doc.pk])
            if created
            else reverse("documents") + f"?batch={doc.pk}"
        )
        self.stdout.write(("Utworzono szkic" if created else "Pominięto duplikat") + f" · {url}")

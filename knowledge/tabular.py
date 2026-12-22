"""Local-only import of delimited files and data from visible XLSX sheets."""

import csv
from io import StringIO
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import iterparse

MAX_SHEETS = 50
MAX_ROWS = 10000
MAX_COLUMNS = 100
MAX_CELLS = 100000
MAX_EXPANDED = 48 * 1024 * 1024


class ImportProblem(ValueError):
    """A message safe to display to the person importing the file."""


def check_archive(path):
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 2500 or sum(e.file_size for e in entries) > MAX_EXPANDED:
                raise ImportProblem("Po rozpakowaniu plik jest zbyt duży. Podziel go na części.")
            if any(e.flag_bits & 1 for e in entries):
                raise ImportProblem("Plik jest zaszyfrowany. Zapisz kopię bez hasła.")
    except BadZipFile:
        raise ImportProblem("Plik jest uszkodzony lub zabezpieczony hasłem. Zapisz nową kopię.") from None


def read_text(path):
    raw = path.read_bytes()
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1250")
    except UnicodeError:
        raise ImportProblem("Nie rozpoznano kodowania. Zapisz plik w UTF-8.") from None
    if any(ord(c) < 32 and c not in "\t\r\n\f" for c in text):
        raise ImportProblem("To nie jest zwykły tekst. Zapisz plik w UTF-8.")
    return text


def _csv_rows(path):
    text = read_text(path)
    try:
        dialect = csv.Sniffer().sniff(text[:16384], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        yield from csv.reader(StringIO(text, newline=""), dialect, strict=True)
    except csv.Error:
        raise ImportProblem("Nie można odczytać wierszy CSV. Sprawdź cudzysłowy i separator.") from None


def _visibility(sheet):
    """Read row and column flags that openpyxl omits in streaming mode.

    The read-only worksheet stream provides the same XML source as iter_rows.
    Only coordinates are collected. Do not copy private values into a preview.
    """
    hidden_rows, hidden_columns = set(), set()
    index = 0
    with sheet._get_source() as source:
        for _, tag in iterparse(source, events=("end",)):
            name = tag.tag.rsplit("}", 1)[-1]
            hidden = tag.get("hidden", "").lower() in ("1", "true")
            if name == "row":
                index = int(tag.get("r", index + 1))
                if not 1 <= index <= MAX_ROWS:
                    raise ImportProblem("Arkusz przekracza 10 000 wierszy. Podziel plik.")
                if hidden or tag.get("ht") in ("0", "0.0"):
                    hidden_rows.add(index)
            elif name == "col" and (hidden or tag.get("width") in ("0", "0.0")):
                first, last = int(tag.get("min")), int(tag.get("max"))
                hidden_columns.update(range(max(first, 1), min(MAX_COLUMNS, last) + 1))
            elif name == "sheetFormatPr" and tag.get("zeroHeight", "").lower() in ("1", "true"):
                raise ImportProblem("Arkusz ma domyślnie ukryte wiersze. Wyeksportuj widoczne dane do CSV.")
            tag.clear()
    return hidden_rows, hidden_columns


def _sheet_rows(sheet):
    if (sheet.max_column or 0) > MAX_COLUMNS or (sheet.max_row or 0) > MAX_ROWS:
        raise ImportProblem("Arkusz przekracza 10 000 wierszy lub 100 kolumn. Podziel plik.")
    # Stop streaming sparse or incorrectly dimensioned worksheets at the same bounds.
    hidden_rows, hidden_columns = _visibility(sheet)
    rows = sheet.iter_rows(max_col=MAX_COLUMNS + 1, max_row=MAX_ROWS + 1)
    for index, row in enumerate(rows, 1):
        if index in hidden_rows:
            yield []  # Preserve original row numbers.
            continue
        if any(c.value is not None for c in row[MAX_COLUMNS:]):
            raise ImportProblem("Arkusz przekracza 100 kolumn.")
        values = [
            cell.value if col not in hidden_columns and cell.data_type not in ("f", "e") else None
            for col, cell in enumerate(row[:MAX_COLUMNS], 1)
        ]
        while values and values[-1] is None:
            values.pop()
        yield values


def format_rows(rows, budget):
    """Repeat column labels on every row so a retrieved fragment is self-contained."""
    header = None
    lines = []
    for number, row in enumerate(rows, 1):
        if number > MAX_ROWS or len(row) > MAX_COLUMNS:
            raise ImportProblem("Tabela przekracza 10 000 wierszy lub 100 kolumn. Podziel plik.")
        budget["cells"] -= len(row)
        if budget["cells"] < 0:
            raise ImportProblem("Plik przekracza 100 000 komórek. Podziel go na części.")
        cells = [" ".join(str(value).split()) if value is not None else "" for value in row]
        if not any(cells):
            continue
        if header is None:
            header = cells
            continue
        pairs = []
        for i, value in enumerate(cells):
            if value:
                key = header[i] if i < len(header) and header[i] else f"Kolumna {i + 1}"
                pairs.append(f"{key}: {value}")
        line = f"Wiersz {number} · " + " | ".join(pairs)
        budget["chars"] -= len(line)
        if budget["chars"] < 0:
            raise ImportProblem("Po odczytaniu tabela jest zbyt długa. Podziel ją na mniejsze pliki.")
        lines.append(line)
    return "\n".join(lines)


def tables(path, limit):
    budget = {"cells": MAX_CELLS, "chars": limit}
    if path.suffix.lower() == ".csv":
        yield "Tabela CSV", format_rows(_csv_rows(path), budget)
        return
    from openpyxl import load_workbook

    check_archive(path)
    workbook = load_workbook(path, read_only=True, keep_links=False, data_only=False)
    try:
        if len(workbook.worksheets) > MAX_SHEETS:
            raise ImportProblem("Plik przekracza 50 arkuszy. Podziel go na części.")
        for sheet in workbook.worksheets:
            if sheet.sheet_state == "visible":
                yield sheet.title, format_rows(_sheet_rows(sheet), budget)
    finally:
        workbook.close()

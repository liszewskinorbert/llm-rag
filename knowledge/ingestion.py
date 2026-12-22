"""Lokalny parser dokumentów -> Markdown -> fragmenty z metadanymi.

Opcjonalny OCR działa lokalnie. Word: numery stron nie są wiarygodne.
"""
import re
from dataclasses import dataclass
from pathlib import Path
from docx import Document as WordDocument
from django.conf import settings
from .tabular import ImportProblem, check_archive, read_text, tables
from .pdf_ocr import MAX_OCR_PAGES, read_scan
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

PARSER_VERSION = 4
SUPPORTED = frozenset({'.txt', '.md', '.pdf', '.docx', '.csv', '.xlsx'})

MAX_DOCUMENT_CHARS = 500_000


@dataclass(frozen=True)
class Section:
    title: str
    text: str
    page: int | None = None


def clean_text(value):
    value = value.replace('\x00', '').replace('\r\n', '\n').replace('\r', '\n')
    value = re.sub(r'[ \t]+', ' ', value)
    value = re.sub(r'\n{3,}', '\n\n', value)
    return value.strip()


def _sections_from_markdown(text, page=None):
    """Zachowuje hierarchię nagłówków; każda sekcja ma nagłówek w treści."""
    title = ''
    buffer = []
    output = []
    for line in clean_text(text).splitlines():
        if re.match(r'^#{1,6}\s+\S', line):
            if clean_text('\n'.join(buffer)):
                output.append(Section(title, clean_text('\n'.join(buffer)), page))
            title = line.lstrip('# ').strip()[:255]
            buffer = [line]
        else:
            buffer.append(line)
    if clean_text('\n'.join(buffer)):
        output.append(Section(title, clean_text('\n'.join(buffer)), page))
    return output


def _table_markdown(table):
    rows = []
    for row in table.rows:
        values = [clean_text(c.text).replace('|', r'\|').replace('\n', ' / ') for c in row.cells]
        rows.append('| ' + ' | '.join(values) + ' |')
    if not rows:
        return ''
    header_count = len(table.rows[0].cells)
    return '\n'.join([rows[0], '| ' + ' | '.join(['---'] * header_count) + ' |', *rows[1:]])


def extract_sections(path, notes=None):
    notes = notes if notes is not None else []
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f'Nieobsługiwany format: {ext}')
    if ext in ('.txt', '.md'):
        text = read_text(path)
        if len(text) > MAX_DOCUMENT_CHARS:
            raise ImportProblem("Plik zawiera więcej niż 500 000 znaków. Podziel go na części.")
        return _sections_from_markdown(text)
    if ext in ('.csv', '.xlsx'):
        notes.append("Pierwszy niepusty wiersz to nagłówek. Sprawdź przypisanie wartości do kolumn.")
        if ext == '.xlsx':
            notes.append("Pominięto ukryte arkusze, wiersze i kolumny, formuły oraz błędy komórek.")
        output = [Section(name, f'## {name}\n{text}') for name, text in tables(path, MAX_DOCUMENT_CHARS) if text]
        if not output:
            raise ImportProblem("Brakuje danych. Potrzebny jest nagłówek i co najmniej jeden wiersz wartości.")
        return output
    if ext == '.pdf':
        output, skipped, scanned = [], [], []
        reader = PdfReader(str(path))
        if reader.is_encrypted is True and not reader.decrypt(''):
            raise ImportProblem("PDF jest chroniony hasłem. Zapisz kopię bez hasła.")
        if len(reader.pages) > 400:
            raise ImportProblem("PDF przekracza 400 stron. Podziel go na części.")
        total = 0
        for number, page in enumerate(reader.pages, 1):
            text = clean_text(page.extract_text() or '')
            if not text and settings.RAG_PDF_OCR:
                if len(scanned) >= MAX_OCR_PAGES:
                    raise ImportProblem("Podziel PDF na części zawierające maksymalnie 10 skanów.")
                scanned.append(number)
                text = clean_text(read_scan(path, number))
            if not text:
                skipped.append(number)
                continue
            total += len(text)
            if total > MAX_DOCUMENT_CHARS:
                raise ImportProblem("PDF zawiera więcej niż 500 000 znaków. Podziel go na części.")
            output.append(Section(f'Strona {number}', f'## Strona {number}\n{text}', number))
        if scanned:
            notes.append("Sprawdź wynik OCR, zwłaszcza liczby i nazwy. Strony: " + ", ".join(map(str, scanned)))
        if skipped:
            notes.append("Pominięto strony bez tekstu: " + ", ".join(map(str, skipped)))
        return output
    check_archive(path)
    doc = WordDocument(str(path))
    lines = []
    for item in doc.iter_inner_content():
        if isinstance(item, Paragraph):
            text = clean_text(item.text)
            if not text:
                continue
            style = (item.style.name or '').lower() if item.style else ''
            m = re.search(r'(?:heading|nagłówek)\s*([1-6])', style)
            if m:
                text = '#' * int(m.group(1)) + ' ' + text
            lines.append(text)
        elif isinstance(item, Table):
            table_text = _table_markdown(item)
            if table_text:
                lines.append(table_text)
    return _sections_from_markdown('\n\n'.join(lines))


def chunk_section(section, size=1100, overlap=130):
    """Fragmenty o ograniczonej długości znaków; nagłówek zachowany w metadanych.
    Struktura nie jest rozcinana pomiędzy sekcjami/stronami.
    """
    if size < 150 or overlap < 0 or overlap >= size:
        raise ValueError('Nieprawidłowe parametry chunkowania')
    text = section.text
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            # Staramy się kończyć na pełnym wierszu, jeśli nie skróci to nadmiernie fragmentu.
            boundary = text.rfind('\n', start + size // 2, end)
            if boundary <= start:
                boundary = text.rfind(' ', start + size // 2, end)
            if boundary > start:
                end = boundary
        part = text[start:end].strip()
        if part:
            chunks.append(part)
        if end == len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def prepare_document(path, size=1100, overlap=130, *, notes=None, layout=None):
    sections = extract_sections(path, notes)
    if layout is not None:
        layout.extend([len(s.text), s.page, s.title] for s in sections)
    markdown = '\n\n'.join(s.text for s in sections)
    if len(markdown) > MAX_DOCUMENT_CHARS:
        raise ImportProblem("Dokument przekracza 500 000 znaków. Podziel go na części.")
    chunks = split_sections(sections, size, overlap)
    if not chunks:
        raise ImportProblem('Nie znaleziono tekstu. Dla skanu PDF włącz OCR lub prześlij plik z warstwą tekstową.')
    return markdown, chunks


def split_sections(sections, size, overlap):
    return [(text, section.page, section.title) for section in sections
            for text in chunk_section(section, size, overlap)]


def reviewed_parts(markdown, layout, size, overlap):
    """Reuse the reviewed parser boundaries, including PDF page numbers and OCR text."""
    if not layout:
        return split_sections(_sections_from_markdown(markdown), size, overlap)
    offset = 0
    sections = []
    for length, page, title in layout:
        sections.append(Section(title, markdown[offset:offset+length], page))
        offset += length + 2
    if offset != len(markdown) + 2 or "\n\n".join(s.text for s in sections) != markdown:
        raise ImportProblem("Układ dokumentu zmienił się. Sprawdź plik ponownie.")
    return split_sections(sections, size, overlap)

def edited_pdf_layout(markdown, layout):
    """Keep provenance only if the preview's page headings can still be matched exactly."""
    if not layout or not all(page is not None for _, page, _ in layout):
        return []
    headings = list(re.finditer(r"^## Strona ([0-9]{1,4}) *$", markdown, re.MULTILINE))
    if (not headings or headings[0].start() != 0
            or [m.group(1) for m in headings] != [str(page) for _, page, _ in layout]):
        return []
    boundaries = [m.start() for m in headings[1:]]
    if any(markdown[end - 2:end] != "\n\n" for end in boundaries):
        return []
    ends = [end - 2 for end in boundaries] + [len(markdown)]
    return [[end - m.start(), page, title] for m, end, (_, page, title) in zip(headings, ends, layout)]

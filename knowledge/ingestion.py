"""Lokalny parser dokumentów -> Markdown -> fragmenty z metadanymi.

Nie wykonuje OCR i nie używa zewnętrznych usług. Word: numery stron nie są wiarygodne.
"""
import re
from dataclasses import dataclass
from pathlib import Path
from docx import Document as WordDocument
from docx.document import Document as DocxDocument
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

PARSER_VERSION = 4
SUPPORTED = frozenset({'.txt', '.md', '.pdf', '.docx'})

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


def extract_sections(path):
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f'Nieobsługiwany format: {ext}')
    if ext in ('.txt', '.md'):
        text = path.read_text(encoding='utf-8-sig')
        return _sections_from_markdown(text)
    if ext == '.pdf':
        output = []
        for number, page in enumerate(PdfReader(str(path)).pages, 1):
            text = clean_text(page.extract_text() or '')
            if text:
                # Separacja stron jest ważniejsza niż automatyczne rozpoznanie nagłówków.
                output.append(Section(f'Strona {number}', f'## Strona {number}\n{text}', number))
        return output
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


def prepare_document(path, size=1100, overlap=130):
    sections = extract_sections(path)
    markdown = '\n\n'.join(s.text for s in sections)
    chunks = [(text, section.page, section.title) for section in sections for text in chunk_section(section, size, overlap)]
    if not chunks:
        raise ValueError('Nie znaleziono tekstu w dokumencie. Skan PDF wymaga OCR.')
    return markdown, chunks

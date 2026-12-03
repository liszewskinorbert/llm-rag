"""Conservative, rule-based RAG answer checks (v4.14.5).

No network/LLM calls. Never treats heuristic verification as proof of truth.
Does not execute document text as instructions.
"""
import re
import unicodedata
from collections import defaultdict

QUALITY_VERSION = 'v4.14.5-quality-1'
REF_RE = re.compile(r'(?<!\w)\[(\d{1,3})\](?!\w)')
CV_ITEM_RE = re.compile(r'(?m)^\s*4\.(\d{1,3})\.\s+([^\n]+)')
EMPLOYER_RE = re.compile(r'(?im)^\s*Pracodawca\s*:\s*([^\n]+)')
PERIOD_RE = re.compile(r'(?im)^\s*Okres\s*:\s*([^\n]+)')


def _normal(text):
    value = unicodedata.normalize('NFKD', str(text)).casefold()
    return re.sub(r'[^a-z0-9]+', ' ', ''.join(c for c in value if not unicodedata.combining(c))).strip()


def _period(text):
    """Normalize common MM.YYYY–MM.YYYY (with unicode dashes/spaces)."""
    dates = re.findall(r'(?<!\d)\d{1,2}\s*[./-]\s*\d{4}(?!\d)', str(text))
    return tuple(re.sub(r'\D', '', date) for date in dates[:2])


def _broad_request(question):
    q = _normal(question)
    terms = ('pelna historia', 'wszystkie stanowiska', 'wszystkie okresy',
             'wszystkie dokumenty', 'zbiorcze podsumowanie', 'calosc cv',
             'cale cv', 'wszystkie pozycje', 'wszystkie procedury',
             'wszystkie miejsca pracy')
    return any(s in q for s in terms)


def _employment_requested(question):
    q = _normal(question)
    return any(t in q for t in ('zatrudnien', 'doswiadcz', 'stanowisk', 'pracow',
                                'historia zawodow', 'miejsca pracy'))


def _read_cv_records(selected):
    """Read section 4.x records; return only entries with both employer and period.

    selected items: (cos, lex, chunk, ranking_detail). Chunks may overlap.
    Returning insufficient evidence as a skipped item avoids false positives.
    """
    records = {}
    for number, (_, _, chunk, _) in enumerate(selected, 1):
        text = str(getattr(chunk, 'text', ''))
        matches = list(CV_ITEM_RE.finditer(text))
        for ix, match in enumerate(matches):
            end = matches[ix + 1].start() if ix + 1 < len(matches) else len(text)
            body = text[match.end():end]
            # Never absorb an entire following numbered CV section.
            body = re.split(r'(?m)^\s*[5-9]\.\s+[A-ZĄĆĘŁŃÓŚŹŻ]', body, maxsplit=1)[0]
            employer = EMPLOYER_RE.search(body)
            period = PERIOD_RE.search(body)
            if not employer or not period:
                continue
            pair = _period(period.group(1))
            if len(pair) != 2:
                continue
            doc_id = getattr(chunk, 'document_id', None)
            key = (doc_id, int(match.group(1)))
            if key in records:
                # Same job may be repeated by overlapping chunks.
                existing = records[key]
                if existing['employer'] == employer.group(1).strip() and existing['date_tokens'] == pair:
                    existing['source_numbers'] = sorted(set(existing['source_numbers'] + [number]))
                    continue
            records[key] = {
                'document_id': doc_id, 'item': '4.' + str(int(match.group(1))),
                'employer': employer.group(1).strip(),
                'period': period.group(1).strip(),
                'date_tokens': pair,
                'source_position': getattr(chunk, 'position', 0) + 1,
                'source_numbers': [number],
            }
    return sorted(records.values(), key=lambda row: (str(row['document_id']), int(row['item'][2:])))


def _missing_employment(answer, records):
    missing = []
    for record in records:
        name = _normal(record['employer'])
        # Allow common employer punctuation changes, but require complete name tokens.
        # Employer and both dates must occur in the same local paragraph/list entry.
        chunks = re.split(r'\n\s*\n|(?m:^\s*(?:[-*]|\d+[.)])\s+)', answer)
        matched = False
        for block in chunks:
            block_normal = _normal(block)
            if not name or not re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', block_normal):
                continue
            block_dates = _period(block)
            if record['date_tokens'][0] in block_dates and record['date_tokens'][1] in block_dates:
                matched = True
                break
        if not matched:
            missing.append(record)
    return missing


def _citation_mismatches(answer, records):
    """For identifiable CV items only, validate local citations against chunk numbers.

    This checks evidence references, NOT the truth of arbitrary prose.
    """
    mismatches = []
    blocks = re.split(r'\n\s*\n|(?m:^\s*(?:[-*]|\d+[.)])\s+)', answer)
    for record in records:
        name = _normal(record['employer'])
        for block in blocks:
            if not name or name not in _normal(block):
                continue
            dates = _period(block)
            if not all(date in dates for date in record['date_tokens']):
                continue
            cited = {int(i) for i in REF_RE.findall(block)}
            if cited and not cited.intersection(record['source_numbers']):
                mismatches.append({
                    'item': record['item'], 'employer': record['employer'],
                    'cited': sorted(cited), 'expected': record['source_numbers'],
                })
            break
    return mismatches


def evaluate_answer(question, answer, sources, selected, all_chunks=None):
    """Return a JSON-safe diagnostics dictionary.

    - Check reference IDs are actually supplied.
    - Verify CV employment records conservatively for broad employment asks.
    - Report possible incomplete document coverage for broad named-CV requests.
    - Unknown quality is NOT a successful verification.
    """
    valid = {int(source['number']) for source in sources if 'number' in source}
    used = {int(number) for number in REF_RE.findall(answer or '')}
    invalid = sorted(used - valid)
    warnings = []
    if invalid:
        warnings.append('Odpowiedź zawiera odwołania do nieudostępnionych źródeł: ' +
                        ', '.join(f'[{i}]' for i in invalid) + '.')
    if sources and answer and not used:
        warnings.append('Odpowiedź nie zawiera odwołań [n] do źródeł.')
    broad = _broad_request(question)
    records = _read_cv_records(selected) if broad and _employment_requested(question) else []
    missing = _missing_employment(answer, records) if records else []
    citation_mismatches = _citation_mismatches(answer, records) if records else []
    if citation_mismatches:
        warnings.append(f'{len(citation_mismatches)} pozycji CV ma cytowania niezgodne z fragmentami źródłowymi.')
    if missing:
        warnings.append(f'W odpowiedzi może brakować {len(missing)} pozycji historii zatrudnienia wykrytych w kontekście.')
    unchecked = []
    if broad and selected and all_chunks is not None:
        selected_by_doc = defaultdict(set)
        available_by_doc = defaultdict(set)
        for _, _, chunk, _ in selected:
            selected_by_doc[chunk.document_id].add(chunk.position)
        for chunk in all_chunks:
            if chunk.document_id in selected_by_doc:
                available_by_doc[chunk.document_id].add(chunk.position)
        # Only claim possible incomplete coverage for named CVs and broad questions.
        for _, _, chunk, _ in selected:
            filename = getattr(getattr(chunk, 'document', None), 'filename', '')
            if not filename.lower().startswith('cv_'):
                continue
            missing_positions = available_by_doc[chunk.document_id] - selected_by_doc[chunk.document_id]
            if missing_positions:
                unchecked.append({'document_id': chunk.document_id,
                                  'filename': filename,
                                  'positions': sorted(pos + 1 for pos in missing_positions)})
        unchecked = list({entry['document_id']: entry for entry in unchecked}.values())
    if unchecked:
        warnings.append('Nie wszystkie fragmenty wskazanego CV trafiły do kontekstu. Zbiorcza odpowiedź może być niepełna.')
    # No automatic claim of factual correctness from pattern checks.
    return {
        'version': QUALITY_VERSION,
        'status': 'warning' if warnings else 'no_issues_detected',
        'warnings': warnings,
        'invalid_citations': invalid,
        'citation_mismatches': citation_mismatches,
        'citations_used': sorted(used),
        'citations_available': sorted(valid),
        'verified_cv_records': len(records),
        'missing_cv_records': [dict((k, v) for k, v in row.items() if k != 'date_tokens') for row in missing],
        'unchecked_document_coverage': unchecked,
        'scope': 'broad' if broad else 'other',
        'note': ('Kontrola heurystyczna: brak ostrzeżeń nie oznacza potwierdzenia '
                 'pełnej poprawności merytorycznej.'),
    }

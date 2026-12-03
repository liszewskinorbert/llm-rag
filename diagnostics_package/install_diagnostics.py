"""Install the per-stage RAG timings in an existing Django cpu_rag checkout.

Usage: python install_diagnostics.py --project-root .
       python install_diagnostics.py --project-root . --dry-run
"""
from __future__ import annotations

import argparse
import re
import shutil
from datetime import datetime
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
PARTIAL = 'knowledge/_rag_timing.html'
INCLUDE = '{% include "' + PARTIAL + '" %}'


def locate_template(root: Path):
    candidates = [
        root / 'knowledge/templates/knowledge/home.html',
        root / 'templates/knowledge/home.html',
    ]
    present = [p for p in candidates if p.exists()]
    if len(present) == 1:
        return present[0]
    if not present:
        raise RuntimeError('Brak pliku home.html pod standardowymi ścieżkami. Niczego nie zmieniono. Prześlij ten szablon do ręcznej integracji.')
    raise RuntimeError('Znaleziono dwa szablony home.html. Nie można bezpiecznie wybrać. Niczego nie zmieniono.')


def updated_template(existing: str):
    if PARTIAL in existing:
        return existing, False
    lines = existing.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if 'Diagnostyka RAG' in line]
    if len(hits) != 1:
        raise RuntimeError('Nie znaleziono dokładnie jednego nagłówka „Diagnostyka RAG” w home.html. Niczego nie zmieniono. Dodaj ręcznie: ' + INCLUDE)
    idx = hits[0]
    line = lines[idx]
    # Only insert after an obvious completed HTML header to avoid breaking its markup.
    if not re.search(r'</h[1-6]\s*>', line, flags=re.IGNORECASE):
        raise RuntimeError('Nagłówek diagnostyki nie kończy się na tej samej linii. Niczego nie zmieniono. Dodaj ręcznie: ' + INCLUDE)
    # Insert AFTER the heading line. This works even if the existing header is inside {% if diagnostics %}.
    eol = '\r\n' if '\r\n' in existing else '\n'
    lines.insert(idx + 1, '  ' + INCLUDE + eol)
    return ''.join(lines), True


def install(root: Path, dry_run: bool):
    root = root.resolve()
    target_rag = root / 'knowledge/rag.py'
    if not target_rag.is_file() or not (root / 'manage.py').is_file():
        raise RuntimeError('Wskazany katalog nie wygląda na projekt cpu_rag: brak manage.py lub knowledge/rag.py.')
    home = locate_template(root)
    data = home.read_text(encoding='utf-8-sig')
    new_data, changed = updated_template(data)
    targets = [
        (PACKAGE / 'knowledge/rag.py', target_rag),
        (PACKAGE / 'knowledge/rag_timing.py', root / 'knowledge/rag_timing.py'),
        (PACKAGE / 'knowledge/templates/knowledge/_rag_timing.html', home.parent / '_rag_timing.html'),
    ]
    for src, _ in targets:
        if not src.is_file():
            raise RuntimeError('Nie znaleziono pliku instalacyjnego: ' + str(src))
    print('Projekt:', root)
    print('Szablon:', home)
    print('Dodanie instrukcji include:', 'tak' if changed else 'już istnieje')
    for _, dst in targets:
        print('Plik docelowy:', dst)
    if dry_run:
        print('TRYB TESTOWY: nie zapisano żadnych plików.')
        return
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup = root / ('backup_rag_diagnostics_' + stamp)
    for _, dst in targets:
        if dst.exists():
            old = backup / dst.relative_to(root)
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, old)
    old = backup / home.relative_to(root)
    old.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(home, old)
    for src, dst in targets:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    if changed:
        home.write_text(new_data, encoding='utf-8')
    print('ZAINSTALOWANO. Kopie zapasowe:', backup)
    print('Następnie: python -m py_compile knowledge/rag.py knowledge/rag_timing.py')
    print('Następnie: python manage.py check')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--project-root', default='.')
    p.add_argument('--dry-run', action='store_true')
    opts = p.parse_args()
    install(Path(opts.project_root), opts.dry_run)

"""Synchronizacja z bezpiecznego katalogu RAG_SYNC_ROOT, uruchamiana komendą systemową."""
import hashlib
from pathlib import Path
from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone
from .models import Document
from .rag import ALLOWED, index_document
from .ingestion import PARSER_VERSION
from .ai_providers import embedding_identifier, ai_scope


def resolve_folder(source):
    if not settings.RAG_SYNC_ROOT:
        raise ValueError('Brak RAG_SYNC_ROOT w .env')
    root = Path(settings.RAG_SYNC_ROOT).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError('RAG_SYNC_ROOT nie jest katalogiem')
    relative = Path(source.relative_path)
    if relative.is_absolute() or '..' in relative.parts or not source.relative_path.strip():
        raise ValueError('Niedozwolona ścieżka katalogu')
    target = (root / relative).resolve(strict=True)
    if not target.is_relative_to(root) or not target.is_dir():
        raise ValueError('Katalog wychodzi poza RAG_SYNC_ROOT lub nie istnieje')
    return target


def sync_folder(source, defer_index=False):
    with ai_scope(source.owner):
        return _sync_folder_scoped(source, defer_index)


def _sync_folder_scoped(source, defer_index=False):
    root = resolve_folder(source)
    iterator = root.rglob('*') if source.recursive else root.glob('*')
    found = set()
    result = {'added': 0, 'updated': 0, 'deleted': 0, 'unchanged': 0, 'queued': 0, 'errors': []}
    for filepath in iterator:
        # Brak podążania za symlinkami; kontrola ścieżki także dla reparse points.
        if filepath.is_symlink() or not filepath.is_file() or filepath.suffix.lower() not in ALLOWED:
            continue
        if not filepath.resolve().is_relative_to(root):
            continue
        relative = filepath.relative_to(root).as_posix()
        found.add(relative)
        try:
            if filepath.stat().st_size > settings.MAX_UPLOAD_MB * 1024 * 1024:
                raise ValueError('Plik przekracza MAX_UPLOAD_MB')
            content = filepath.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            doc = Document.objects.filter(owner=source.owner, source_folder=source,
                                          source_relative_path=relative).first()
            if doc and doc.source_sha256 == digest and (
                doc.status in ('pending', 'processing') or (
                    doc.status == 'ready' and doc.embedding_model == embedding_identifier()
                    and doc.parser_version == PARSER_VERSION)):
                result['unchanged'] += 1
                continue
            is_new = doc is None
            if is_new:
                doc = Document(owner=source.owner, source_folder=source, source_relative_path=relative)
            # Plik w media przechowywany niezależnie od oryginału, nie modyfikujemy źródła.
            previous_file = doc.file.name if not is_new else None
            doc.file.save(filepath.name, ContentFile(content), save=False)
            doc.filename = filepath.name[:255]
            doc.source_sha256 = digest
            if defer_index:
                doc.status = 'pending'
                doc.error = ''
            doc.save()
            try:
                if not defer_index:
                    index_document(doc)
            except Exception:
                # Przy błędzie zachowujemy plik i status failed do ponownej próby.
                raise
            else:
                result['added' if is_new else 'updated'] += 1
                if defer_index:
                    result['queued'] += 1
                if previous_file:
                    doc.file.storage.delete(previous_file)
        except Exception as exc:
            result['errors'].append(f'{relative}: {str(exc)[:180]}')
    # Usuwamy tylko dokumenty tego konkretnego źródła, nie uploadowane ręcznie.
    if not result['errors']:
        missing = Document.objects.filter(source_folder=source).exclude(source_relative_path__in=found)
        for doc in missing:
            doc.file.delete(save=False)
            doc.delete()
            result['deleted'] += 1
    source.last_sync = timezone.now()
    source.last_error = '\n'.join(result['errors'])[:2000]
    source.save(update_fields=['last_sync', 'last_error'])
    return result

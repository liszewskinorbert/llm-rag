# cpu_rag department ACL v1
"""Synchronizacja z bezpiecznego katalogu RAG_SYNC_ROOT, uruchamiana komendą systemową."""
import hashlib
from pathlib import Path
from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone
from .models import Document
from .department_acl import department_root, data_model_scope
from .rag import ALLOWED, index_document
from .ingestion import PARSER_VERSION
from .ai_providers import embedding_identifier, ai_scope


def resolve_folder(source):
    root = department_root(source.department)
    relative = Path(source.relative_path)
    if relative.is_absolute() or '..' in relative.parts or not source.relative_path.strip():
        raise ValueError('Niedozwolona ścieżka katalogu')
    target = (root / relative).resolve(strict=True)
    if not target.is_relative_to(root) or not target.is_dir():
        raise ValueError('Katalog wychodzi poza RAG_SYNC_ROOT lub nie istnieje')
    return target


def sync_folder(source, defer_index=False):
    with data_model_scope(source.owner):
        return _sync_folder_scoped(source, defer_index)


def _sync_folder_scoped(source, defer_index=False):
    root = resolve_folder(source)
    if Document.objects.filter(source_folder=source).exclude(department=source.department).exists():
        raise ValueError('Źródło i część dokumentów są przypisane do różnych działów.')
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
            if filepath.stat().st_nlink > 1:
                raise ValueError('Pliki z dowiązaniami twardymi nie są importowane')
            if filepath.stat().st_size > settings.MAX_UPLOAD_MB * 1024 * 1024:
                raise ValueError('Plik przekracza MAX_UPLOAD_MB')
            content = filepath.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            doc = Document.objects.filter(owner=source.owner, source_folder=source,
                                          source_relative_path=relative).first()
            if doc and doc.source_sha256 == digest and (
                doc.status in ('review', 'pending', 'processing') or (
                    doc.status == 'ready' and doc.embedding_model == embedding_identifier()
                    and doc.parser_version == PARSER_VERSION)):
                result['unchanged'] += 1
                continue
            if doc and doc.status in ('pending', 'processing'):
                raise ValueError('Dokument jest w trakcie indeksowania; synchronizacja wstrzymana.')
            is_new = doc is None
            if is_new:
                doc = Document(owner=source.owner, department=source.department, source_folder=source, source_relative_path=relative)
            # Plik w media przechowywany niezależnie od oryginału, nie modyfikujemy źródła.
            previous_file = doc.file.name if not is_new else None
            doc.file.save(filepath.name, ContentFile(content), save=False)
            doc.filename = filepath.name[:255]
            doc.source_sha256 = digest
            doc.status = 'review'
            doc.error = ''
            doc.save()
            try:
                from .models import KnowledgeReview
                KnowledgeReview.objects.filter(document=doc).update(approved_hash='', validated_hash='')
            except Exception:
                # Przy błędzie zachowujemy plik i status failed do ponownej próby.
                raise
            else:
                result['added' if is_new else 'updated'] += 1
                result['queued'] += 1
                if previous_file:
                    doc.file.storage.delete(previous_file)
        except Exception as exc:
            result['errors'].append(f'{relative}: {str(exc)[:180]}')
    # Usuwamy tylko dokumenty tego konkretnego źródła, nie uploadowane ręcznie.
    # Brak automatycznego kasowania przy zniknięciu pliku źródłowego.
    source.last_sync = timezone.now()
    source.last_error = '\n'.join(result['errors'])[:2000]
    source.save(update_fields=['last_sync', 'last_error'])
    return result

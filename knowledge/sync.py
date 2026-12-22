"""Read files from a department's folder and stage verified copies for review."""

import hashlib
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .ai_providers import embedding_identifier
from .department_acl import data_model_scope, department_root
from .document_import import (
    ImportProblem,
    inspect_source,
    is_local,
    local_allowed,
    local_report,
    validate_local,
)
from .ingestion import PARSER_VERSION, SUPPORTED
from .knowledge_review import canonical, digest
from .models import Document, FolderSource, KnowledgeReview

logger = logging.getLogger(__name__)


def resolve_folder(source):
    root = department_root(source.department)
    relative = Path(source.relative_path)
    if relative.is_absolute() or ".." in relative.parts or not source.relative_path.strip():
        raise ValueError("Niedozwolona ścieżka katalogu")
    raw = root / relative
    target = raw.resolve(strict=True)
    if not target.is_relative_to(root) or target != raw or not target.is_dir():
        raise ValueError("Wybierz istniejący katalog działu bez dowiązań.")
    return target


def _remove_copy(storage, name):
    try:
        storage.delete(name)
    except OSError:
        logger.warning("Nie udało się usunąć poprzedniej kopii pliku po synchronizacji.")


def _staged_copy(source, path, relative):
    if len(relative) > 1024:
        raise ImportProblem("Skróć ścieżkę do pliku.")
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_nlink > 1:
            raise ImportProblem("Pliki z dowiązaniami twardymi nie są importowane.")
        maximum = settings.MAX_UPLOAD_MB * 1024 * 1024
        content = stream.read(maximum + 1)
    if len(content) > maximum:
        raise ImportProblem(f"Plik przekracza {settings.MAX_UPLOAD_MB} MB.")
    if not content:
        raise ImportProblem("Plik jest pusty.")
    checksum = hashlib.sha256(content).hexdigest()
    docs = source.documents.filter(
        owner=source.owner, department=source.department, source_relative_path=relative
    )
    previous = docs.only(
        "pk", "source_sha256", "status", "index_mode", "embedding_model", "parser_version"
    ).first()
    if (
        previous
        and previous.source_sha256 == checksum
        and (
            previous.status in ("review", "pending", "processing")
            or (
                previous.status == "ready"
                and previous.parser_version == PARSER_VERSION
                and (previous.index_mode == "text" or previous.embedding_model == embedding_identifier())
            )
        )
    ):
        return "unchanged"
    if previous and previous.status in ("pending", "processing"):
        raise ImportProblem("Poczekaj na zakończenie indeksowania.")
    # Parse exactly the bytes to be stored. A broken replacement cannot withdraw a good index.
    with TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / ("source" + path.suffix.lower())
        snapshot.write_bytes(content)
        text, metadata = inspect_source(snapshot)
    local = local_allowed(source.department)
    if local:
        validate_local(text)
    fingerprint = digest(canonical(text))
    if (
        Document.objects.filter(department=source.department, status="ready", published_hash=fingerprint)
        .exclude(pk=previous.pk if previous else None)
        .exists()
    ):
        return "duplicates"

    saved = None
    try:
        with transaction.atomic():
            if (
                not FolderSource.objects.select_for_update()
                .filter(
                    pk=source.pk,
                    owner=source.owner,
                    department=source.department,
                    enabled=True,
                    relative_path=source.relative_path,
                    recursive=source.recursive,
                )
                .exists()
            ):
                raise ImportProblem("Konfiguracja folderu zmieniła się. Ponów synchronizację.")
            doc = docs.select_for_update().first()
            if (
                doc
                and (
                    not previous
                    or doc.pk != previous.pk
                    or doc.status != previous.status
                    or doc.source_sha256 != previous.source_sha256
                )
            ) or (previous and not doc):
                raise ImportProblem("Dokument zmienił się. Ponów synchronizację.")
            if not doc:
                doc = Document(
                    owner=source.owner,
                    department=source.department,
                    source_folder=source,
                    source_relative_path=relative,
                )
            old_name = doc.file.name
            doc.file.save(path.name, ContentFile(content), save=False)
            saved = (doc.file.storage, doc.file.name)
            doc.filename = path.name[:255]
            doc.source_sha256 = checksum
            doc.status, doc.error = "review", ""
            doc.save()

            review = KnowledgeReview.objects.select_for_update().filter(document=doc).first()
            if local and (not review or is_local(review)):
                if review is None:
                    review = KnowledgeReview(document=doc)
                else:
                    review.history.append(
                        {
                            "action": "sync",
                            "source_hash": review.source_hash,
                            "draft": review.draft,
                            "report": review.report,
                        }
                    )
                review.original = review.draft = text
                review.source_hash, review.validated_hash = checksum, digest(text)
                review.report = local_report(text, metadata)
                review.approved_hash = ""
                review.save()
            elif review:
                review.approved_hash = review.validated_hash = ""
                review.save(update_fields=["approved_hash", "validated_hash", "updated_at"])
            if old_name and old_name != doc.file.name:
                transaction.on_commit(lambda: _remove_copy(doc.file.storage, old_name), robust=True)
        return "updated" if previous else "added"
    except Exception:
        if saved:
            _remove_copy(*saved)
        raise


def sync_folder(source, defer_index=False):
    """The legacy defer_index flag is accepted. Synchronization always requires approval."""
    if not source.enabled:
        raise ValueError("Synchronizacja folderu jest wyłączona.")
    with data_model_scope(source.owner):
        root = resolve_folder(source)
        if source.documents.exclude(department=source.department).exists():
            raise ValueError("Źródło i część dokumentów są przypisane do różnych działów.")
        iterator = root.rglob("*") if source.recursive else root.glob("*")
        result = {
            "added": 0,
            "updated": 0,
            "deleted": 0,
            "unchanged": 0,
            "duplicates": 0,
            "queued": 0,
            "errors": [],
        }
        for path in iterator:
            rel = path.relative_to(root)
            if path.suffix.lower() not in SUPPORTED or any(p.startswith((".", "~$")) for p in rel.parts):
                continue
            try:
                if path.is_symlink() or not path.is_file() or path.resolve(strict=True) != path:
                    continue
                outcome = _staged_copy(source, path, rel.as_posix())
                result[outcome] += 1
                if outcome in ("added", "updated"):
                    result["queued"] += 1
            except ImportProblem as exc:
                result["errors"].append(f"{rel}: {exc}")
            except Exception:
                logger.exception("Błąd synchronizacji źródła %s.", source.pk)
                result["errors"].append(f"{rel}: nie udało się odczytać lub zapisać kopii pliku.")
        # Never delete a document merely because its source disappeared.
        source.last_sync = timezone.now()
        source.last_error = "\n".join(result["errors"])[:2000]
        source.save(update_fields=["last_sync", "last_error"])
        return result

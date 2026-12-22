"""Intake and explicit human approval for departments working entirely locally."""

import hashlib
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core import signing
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import get_valid_filename

from . import review_convergence
from .department_acl import DEPARTMENTS
from .document_versions import previous_upload, read_replacements
from .indexing_queue import eligible_documents
from .ingestion import MAX_DOCUMENT_CHARS, SUPPORTED, edited_pdf_layout, prepare_document, reviewed_parts
from .knowledge_review import canonical, digest, file_hash, screen
from .models import Document, KnowledgeReview
from .tabular import ImportProblem

logger = logging.getLogger(__name__)
LOCAL = "local-v1"
MAX_FILES = 10
BATCH_BYTES = 20 * 1024 * 1024
TOKEN_SALT = "knowledge.local-review.v1"


def local_allowed(group):
    # A configured OpenAI review must never turn into a local approval on provider failure.
    return bool(
        settings.KQG_LOCAL_REVIEW
        and group
        and group.name in DEPARTMENTS
        and group.name not in settings.KQG_CLOUD_DEPARTMENTS
    )


def is_local(review):
    return review is not None and review.report.get("review_method") == LOCAL


def inspect_source(path):
    notes, layout = [], []
    try:
        text, chunks = prepare_document(
            path, settings.RAG_CHUNK_SIZE, settings.RAG_CHUNK_OVERLAP, notes=notes, layout=layout
        )
    except ImportProblem:
        raise
    except Exception as exc:
        logger.info("Import failed for %s (%s)", Path(path).suffix, type(exc).__name__)
        raise ImportProblem("Nie można odczytać pliku. Sprawdź format, hasło i poprawność pliku.") from None
    return text, {"notes": notes, "layout": layout, "chunks": len(chunks)}


def validate_local(text):
    if not review_convergence.clean_output(text):
        raise ImportProblem("Usuń z pliku sekcje raportu lub pytań do autora i prześlij go ponownie.")
    # Use the same secret check as cloud review without the remote service's payload limit.
    try:
        screen(text, limit=None)
    except ValidationError:
        raise ImportProblem(
            "Tekst może zawierać hasło lub klucz dostępu. Usuń go i spróbuj ponownie."
        ) from None


def local_report(text, meta):
    return {
        "review_method": LOCAL,
        "draft_hash": digest(text),
        "kind": "Sprawdzenie lokalne",
        "summary": "Odczytano treść i sprawdzono duplikaty. Za poprawność informacji odpowiada zatwierdzający.",
        "missing": [],
        "comparisons": [],
        "exact_ids": [],
        **meta,
    }


def _find_existing(group, source, content_hash):
    return (
        Document.objects.filter(department=group)
        .exclude(status="superseded")
        .filter(
            Q(source_sha256=source)
            | Q(content_hash=content_hash)
            | Q(status="ready", published_hash=content_hash)
        )
        .only("pk", "filename", "status")
        .first()
    )


def import_file(user, group, upload):
    """Parse before writing permanent files. Return (document, created)."""
    try:
        name = get_valid_filename(Path(upload.name).name)
    except SuspiciousFileOperation:
        raise ImportProblem("Nadaj plikowi nazwę z rozszerzeniem.") from None
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise ImportProblem("Nieobsługiwany format. Wybierz TXT, MD, PDF, DOCX, CSV lub XLSX.")
    if not upload.size:
        raise ImportProblem("Plik jest pusty.")
    if upload.size > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise ImportProblem(f"Plik przekracza {settings.MAX_UPLOAD_MB} MB.")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / ("source" + suffix)
        h = hashlib.sha256()
        with path.open("wb") as stream:
            for block in upload.chunks():
                stream.write(block)
                h.update(block)
        source = h.hexdigest()
        existing = (
            Document.objects.filter(department=group, source_sha256=source)
            .exclude(status="superseded")
            .only("pk", "filename", "status")
            .first()
        )
        if existing:
            return existing, False
        text, meta = inspect_source(path)

    local = local_allowed(group)
    if local:
        validate_local(text)
    content_hash = digest(canonical(text))
    existing = _find_existing(group, source, content_hash)
    if existing:
        return existing, False

    upload.seek(0)
    # Friendly label and storage path are separate. Avoid OS path and UTF-8 byte limits.
    filename = Path(upload.name).name
    name = Path(name).stem.encode("utf-8")[:140].decode("utf-8", "ignore") + suffix
    doc = Document(
        owner=user,
        department=group,
        filename=filename,
        source_sha256=source,
        content_hash=content_hash,
        status="review",
    )
    doc.file.save(name, upload, save=False)
    try:
        with transaction.atomic():
            doc.save(force_insert=True)
            if local:
                KnowledgeReview.objects.create(
                    document=doc,
                    source_hash=source,
                    original=text,
                    draft=text,
                    report=local_report(text, meta),
                    validated_hash=digest(text),
                )
    except Exception as exc:
        doc.file.delete(save=False)
        if isinstance(exc, IntegrityError):
            existing = _find_existing(group, source, content_hash)
            if existing:
                return existing, False
        raise
    return doc, True


def _version(doc, user, review, source, text, meta):
    return [
        user.pk,
        doc.pk,
        doc.owner_id,
        doc.department_id,
        doc.department.name,
        doc.file.name,
        source,
        digest(text),
        digest(str(meta)),
        review.updated_at.isoformat() if review else None,
    ]


def preview(doc, user, review):
    """Also works for old uploads and files copied by folder sync. GET never writes."""
    if not local_allowed(doc.department) or (review and not is_local(review)):
        raise ImportProblem("Ten dokument wymaga analizy zgodnej z polityką działu.")
    if not doc.file:
        raise ImportProblem("Brakuje pliku źródłowego.")
    source = file_hash(doc)
    if doc.source_sha256 and doc.source_sha256 != source:
        raise ImportProblem("Plik źródłowy został zmieniony. Prześlij go ponownie.")
    if review and review.source_hash == source and review.validated_hash == digest(review.draft):
        text = review.draft
        meta = {k: review.report[k] for k in ("layout", "notes", "chunks")}
    else:
        text, meta = inspect_source(doc.file.path)
    validate_local(text)
    version = _version(doc, user, review, source, text, meta)
    return {
        "text": text,
        "source": source,
        "meta": meta,
        "version": version,
        "edited": bool(review and review.source_hash == source and review.original != text),
        "token": signing.dumps(version, salt=TOKEN_SALT),
    }


def same_content(doc, text):
    """Include older installations and synced sources with no upload fingerprint."""
    others = Document.objects.filter(
        department_id=doc.department_id, status__in=["ready", "pending", "processing"]
    ).exclude(pk=doc.pk)
    value = digest(canonical(text))
    return others.filter(Q(content_hash=value) | Q(status="ready", published_hash=value)).exists()


def approve_batch(user, selected, index_mode, displayed, *, replacements=()):
    """All or nothing, including checks for a stale preview or a forged selection."""
    if not 1 <= len(selected) <= MAX_FILES or index_mode not in ("text", "hybrid"):
        raise ImportProblem("Wybierz dokumenty i sposób wyszukiwania.")
    try:
        versions = [signing.loads(value, salt=TOKEN_SALT, max_age=3600) for value in selected]
    except signing.BadSignature:
        raise ImportProblem("Podgląd wygasł lub został zmieniony. Sprawdź go ponownie.") from None
    ids = {v[1] for v in versions}
    if not ids.issubset(displayed) or len(ids) != len(selected) or len({v[3] for v in versions}) != 1:
        raise ImportProblem("Sprawdź wybór plików. Zatwierdzaj jeden dział na raz.")
    prepared = {}
    docs = eligible_documents(user).filter(pk__in=ids, status="review").select_related("department")
    for doc in docs:
        review = KnowledgeReview.objects.filter(document=doc).first()
        data = preview(doc, user, review)
        if data["version"] not in versions:
            raise ImportProblem("Dokument zmienił się od podglądu. Sprawdź go ponownie.")
        prepared[doc.pk] = data
    if prepared.keys() != ids:
        raise ImportProblem("Co najmniej jeden dokument jest niedostępny lub już zatwierdzony.")

    choices = read_replacements(replacements, prepared)
    with transaction.atomic():
        for pk in sorted(ids):
            doc = eligible_documents(user).select_for_update().filter(pk=pk, status="review").first()
            review = KnowledgeReview.objects.select_for_update().filter(document_id=pk).first()
            data = prepared[pk]
            text, meta = data["text"], data["meta"]
            if (
                not doc
                or not local_allowed(doc.department)
                or _version(doc, user, review, file_hash(doc), text, meta) != data["version"]
            ):
                raise ImportProblem("Zmieniono plik lub dostęp. Odśwież podgląd.")
            if same_content(doc, text):
                raise ImportProblem(f"{doc.filename} ma taką samą treść jak inny dokument w dziale.")
            if not review:
                review = KnowledgeReview(document=doc)
            elif review.source_hash != data["source"] or review.approved_hash:
                review.history.append(
                    {"action": "local_review", "draft": review.draft, "report": review.report}
                )
            if review.source_hash != data["source"]:
                review.original = text
            review.source_hash = data["source"]
            review.draft = text
            review.report = local_report(text, meta)
            review.report.update(
                approved_by=user.pk,
                approved_at=timezone.now().isoformat(),
                department_id=doc.department_id,
                original_hash=digest(review.original),
            )
            if pk in choices:
                try:
                    previous_upload(doc, user.pk, choices[pk], lock=True)
                except ValidationError as exc:
                    raise ImportProblem(" ".join(exc.messages)) from None
                review.report["replaces"] = choices[pk]
            review.approved_hash = review.validated_hash = digest(text)
            review.save()
            doc.index_mode = index_mode
            doc.status, doc.error = "pending", ""
            doc.save(update_fields=["index_mode", "status", "error"])
    return sorted(ids)


def update_draft(user, doc, token, draft, *, reset=False):
    """Save an unapproved correction. The uploaded file and the original extraction stay intact."""
    if doc.source_folder_id:
        raise ImportProblem("Popraw dokument w folderze źródłowym i ponów synchronizację.")
    review = KnowledgeReview.objects.filter(document=doc).first()
    previous = preview(doc, user, review)
    try:
        version = signing.loads(token, salt=TOKEN_SALT, max_age=3600)
    except signing.BadSignature:
        raise ImportProblem("Podgląd wygasł. Otwórz dokument ponownie.") from None
    if version != previous["version"]:
        raise ImportProblem("Dokument zmienił się w innej karcie. Sprawdź najnowszą wersję.")
    if reset:
        text, meta = inspect_source(doc.file.path)
    else:
        text = draft.replace("\r\n", "\n").strip()
        if not text or len(text) > MAX_DOCUMENT_CHARS or "\x00" in text:
            raise ImportProblem("Podaj od 1 do 500 000 znaków zwykłego tekstu.")
        if text == previous["text"]:
            return
        layout = edited_pdf_layout(text, previous["meta"]["layout"])
        parts = reviewed_parts(text, layout, settings.RAG_CHUNK_SIZE, settings.RAG_CHUNK_OVERLAP)
        if not parts:
            raise ImportProblem("Wpisz treść dokumentu.")
        notes = ["Poprawiono tekst ręcznie. Oryginał zachowano."]
        if doc.filename.lower().endswith(".pdf") and not layout:
            notes.append(
                "Układ stron zmienił się. Cytaty będą wskazywać sekcje tekstu bez numerów stron PDF."
            )
        meta = {"notes": notes, "layout": layout, "chunks": len(parts)}
    validate_local(text)
    with transaction.atomic():
        current = eligible_documents(user).select_for_update().filter(pk=doc.pk, status="review").first()
        fresh = KnowledgeReview.objects.select_for_update().filter(document=doc).first()
        if (
            not current
            or not local_allowed(current.department)
            or current.source_folder_id
            or _version(current, user, fresh, file_hash(current), previous["text"], previous["meta"])
            != version
        ):
            raise ImportProblem("Dokument lub uprawnienia zmieniły się podczas edycji.")
        if same_content(current, text):
            raise ImportProblem("W dziale jest już dokument o tej treści.")
        if fresh is None:
            fresh = KnowledgeReview(document=current, original=previous["text"])
        if reset:
            fresh.original = text
        fresh.source_hash = previous["source"]
        fresh.draft = text
        fresh.report = local_report(text, meta)
        fresh.report.update(edited_by=user.pk, edited_at=timezone.now().isoformat())
        fresh.approved_hash = ""
        fresh.validated_hash = digest(text)
        fresh.save()
        current.content_hash = digest(canonical(text))
        current.save(update_fields=["content_hash"])

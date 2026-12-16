# cpu_rag department ACL v1
"""Owner-scoped document library and queue UI; uses the existing indexer."""
import hashlib
import logging
import os
from pathlib import Path
import subprocess
import sys

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import SuspiciousFileOperation
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Case, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Document, IndexingJob
from .department_acl import department_filter, department_groups, choose_department, is_admin, scope_token
from .rag import ALLOWED
from .indexing_queue import eligible_documents, configuration, expire_queued, active_job, old_running

MAX_FILES = 10
BATCH_BYTES = 20 * 1024 * 1024
PAGE_SIZE = 25
ACTIVE = ("queued", "running")
STATES = ("review", "pending", "processing", "ready", "failed", "superseded")
logger = logging.getLogger(__name__)


def queue_state(user):
    docs = Document.objects.filter(department_filter(user))
    expire_queued(user)
    job = active_job(user) or IndexingJob.objects.filter(owner=user, acl_scope=scope_token(user)).order_by("-created_at", "-pk").first()
    counts = {key: docs.filter(status=key).count() for key in STATES}
    return docs, job, counts


@login_required
@require_GET
@never_cache
def documents(request):
    docs, job, counts = queue_state(request.user)
    chosen = request.GET.get("status", "")
    if chosen in STATES:
        docs = docs.filter(status=chosen)
    else:
        chosen = ""
    docs = docs.only("id", "filename", "status", "uploaded_at", "chunk_count", "owner_id", "department__name").select_related("department").annotate(
        has_markdown=Case(When(normalized_text="", then=Value(False)), default=Value(True), output_field=BooleanField())
    ).order_by("-uploaded_at", "-pk")
    mode, batch = configuration()
    eligible_count = eligible_documents(request.user).filter(status="pending").count()
    return render(request, "knowledge/workbench_documents.html", {
        "doc_page": Paginator(docs, PAGE_SIZE).get_page(request.GET.get("page")),
        "doc_filter": chosen, "job": job if job and job.acl_scope == scope_token(request.user) else None, "active": bool(job and job.status in ACTIVE),
        "counts": counts, "departments": department_groups(request.user),
        "departments_ids": set(department_groups(request.user).values_list("pk", flat=True)),
        "pending_owned": bool(eligible_count), "eligible_count": eligible_count,
        "indexing_mode": mode, "batch_size": batch, "old_running": old_running(job),
        "max_files": MAX_FILES, "max_total_mib": BATCH_BYTES // (1024 * 1024),
        "max_file_mib": settings.MAX_UPLOAD_MB,
    })


@login_required
@require_POST
def documents_upload(request):
    group = choose_department(request.user, request.POST.get("department", ""))
    if group is None:
        messages.error(request, "Wybierz dział, do którego masz prawo dodawać dokumenty.")
        return redirect("documents")
    files = request.FILES.getlist("files") or request.FILES.getlist("file")
    if not files:
        messages.error(request, "Wybierz przynajmniej jeden dokument.")
        return redirect("documents")
    if len(files) > MAX_FILES or sum(f.size for f in files) > BATCH_BYTES:
        messages.error(request, f"Jedna paczka może zawierać maksymalnie {MAX_FILES} plików i {BATCH_BYTES // (1024 * 1024)} MB łącznie.")
        return redirect("documents")
    accepted = duplicate = rejected = 0
    docs = Document.objects.filter(department=group)
    for f in files:
        try:
            name = get_valid_filename(Path(f.name).name)
        except SuspiciousFileOperation:
            rejected += 1
            continue
        if not (0 < f.size <= settings.MAX_UPLOAD_MB * 1024 * 1024) or Path(name).suffix.lower() not in ALLOWED:
            messages.warning(request, f"Pominięto plik {name[:255]}: pusty, za duży lub w nieobsługiwanym formacie.")
            rejected += 1
            continue
        digest = hashlib.sha256()
        for block in f.chunks():
            digest.update(block)
        f.seek(0)
        sha = digest.hexdigest()
        if docs.filter(source_sha256=sha, status__in=("review", "pending", "processing", "ready")).exists():
            duplicate += 1
            continue
        # Keep the extension when limiting very long names.
        suffix = Path(name).suffix
        filename = name if len(name) <= 255 else Path(name).stem[:255-len(suffix)] + suffix
        f.name = filename
        try:
            Document.objects.create(owner=request.user, department=group, file=f, filename=filename, source_sha256=sha, status="review")
        except OSError:
            logger.exception("Nie można zapisać jednego z plików w kolejce.")
            rejected += 1
            continue
        accepted += 1
    if accepted:
        messages.success(request, f"Dodano do analizy: {accepted}. Otwórz „Analiza wiedzy”.")
    if duplicate:
        messages.info(request, f"Pominięto duplikaty: {duplicate}.")
    if rejected:
        messages.warning(request, f"Nie dodano plików: {rejected}.")
    return redirect("documents")


def spawn_job(request, document=None, *, retry=False):
    owner = request.user
    expire_queued(owner)
    scope = eligible_documents(owner)
    mode, batch = configuration()
    if document is not None:
        scope = scope.filter(pk=document.pk)
    if active_job(owner):
        messages.info(request, "Indeksowanie już trwa. Oczekujące dokumenty pozostają w kolejce.")
        return False
    retry_failed = document is None and request.POST.get("retry_failed") == "on"
    states = ("pending", "failed") if retry_failed else (("failed",) if retry else ("pending",))
    if not scope.filter(status__in=states).exists():
        messages.info(request, "Nie ma dokumentów dostępnych do indeksowania w Twoim zakresie uprawnień.")
        return False
    try:
        with transaction.atomic():
            job = IndexingJob.objects.create(owner=owner, acl_scope=scope_token(owner), limit=1 if document else batch, retry_failed=retry_failed)
            if retry and not scope.filter(status="failed").update(status="pending"):
                raise ValueError("state changed")
    except IntegrityError:
        messages.info(request, "Indeksowanie już trwa. Oczekujące dokumenty pozostają w kolejce.")
        return False
    except ValueError:
        messages.info(request, "Ponowić można tylko nieudany dokument.")
        return False
    args = [sys.executable, str(settings.BASE_DIR / "manage.py"), "process_rag_queue",
            "--limit", str(job.limit), "--owner", str(owner.pk), "--job-id", str(job.pk)]
    if document is not None:
        args += ["--document-id", str(document.pk)]
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        subprocess.Popen(args, cwd=str(settings.BASE_DIR), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
    except OSError:
        logger.exception("Nie można uruchomić kolejki dokumentów RAG (job=%s).", job.pk)
        IndexingJob.objects.filter(pk=job.pk, owner=owner, status="queued").update(
            status="failed", finished_at=timezone.now(), output="Nie udało się uruchomić procesu.")
        if retry and document is not None:
            scope.filter(status="pending").update(status="failed")
        messages.error(request, "Nie udało się uruchomić indeksowania. Spróbuj ponownie.")
        return False
    messages.success(request, "Uruchomiono zadanie indeksowania w tle.")
    return True


def start_after_approval(request, pk):
    """Called after commit; a launch failure must not undo the approval."""
    try:
        if configuration()[0] == 'auto':
            doc = eligible_documents(request.user).filter(pk=pk, status='pending').first()
            if doc is not None:
                spawn_job(request, doc)
    except Exception:
        logger.exception('Nie można automatycznie uruchomić zadania (document=%s).', pk)
        messages.warning(request, 'Dokument zatwierdzono; automatyczny start nie powiódł się. Sprawdź kolejkę.')


@login_required
@require_POST
def documents_start(request):
    spawn_job(request)
    return redirect("documents")


@login_required
@require_POST
def documents_retry(request, pk):
    doc = get_object_or_404(eligible_documents(request.user), pk=pk)
    if doc.status == "failed":
        spawn_job(request, doc, retry=True)
    else:
        messages.info(request, "Ponowić można tylko nieudany dokument.")
    return redirect("documents")


@login_required
@require_POST
def documents_delete(request, pk):
    doc = get_object_or_404(Document.objects.filter(department_filter(request.user)).filter(**({} if is_admin(request.user) else {'owner': request.user, 'department__in': department_groups(request.user)})), pk=pk)
    if doc.status == "processing" or (doc.status == "pending" and IndexingJob.objects.filter(status__in=ACTIVE).exists()) or IndexingJob.objects.filter(owner_id=doc.owner_id, status__in=ACTIVE).exists():
        messages.info(request, "Poczekaj, aż bieżące indeksowanie się zakończy.")
    else:
        file = doc.file
        doc.delete()
        try:
            if file:
                file.delete(save=False)
        except OSError:
            logger.exception("Dokument usunięto z bazy, ale jego plik wymaga sprzątnięcia.")
        messages.success(request, "Usunięto dokument z biblioteki.")
    return redirect("documents")


@login_required
@require_GET
@never_cache
def documents_status(request):
    _, job, counts = queue_state(request.user)
    return JsonResponse({"counts": counts, "active": bool(job and job.status in ACTIVE), "job": (
        {"id": job.pk, "status": job.status, "total": job.total,
         "succeeded": job.succeeded, "failed": job.failed_count} if job and job.acl_scope == scope_token(request.user) else None
    )})

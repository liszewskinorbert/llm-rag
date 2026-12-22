"""Department-scoped library, guided import and queue controls."""

import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Case, Count, Q, Value, When
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .department_acl import department_filter, department_groups, choose_department, is_admin, scope_token
from .document_import import (
    BATCH_BYTES,
    MAX_FILES,
    ImportProblem,
    approve_batch,
    import_file,
    is_local,
    local_allowed,
    preview,
    same_content,
    update_draft,
)
from .document_versions import replacement_option
from .indexing_queue import ACTIVE, active_job, configuration, eligible_documents, expire_queued, old_running
from .ingestion import MAX_DOCUMENT_CHARS, SUPPORTED
from .local_models import model_inventory
from .models import Document, FolderSource, IndexingJob, KnowledgeReview

PAGE_SIZE = 25
STATES = {
    "review": "Do sprawdzenia",
    "pending": "W kolejce",
    "processing": "Przetwarzanie",
    "ready": "Gotowe",
    "failed": "Z błędem",
    "superseded": "Zastąpione",
}
logger = logging.getLogger(__name__)


def queue_state(user):
    docs = Document.objects.filter(department_filter(user))
    expire_queued(user)
    job = active_job(user) or IndexingJob.objects.filter(owner=user, acl_scope=scope_token(user)).first()
    counts = docs.aggregate(**{key: Count("pk", filter=Q(status=key)) for key in STATES})
    return docs, job, counts


def _ids(raw):
    parts = raw.split(",")
    if len(parts) > MAX_FILES or not all(re.fullmatch(r"[1-9][0-9]{0,17}", key) for key in parts):
        raise Http404
    return list(dict.fromkeys(map(int, parts)))


def _batch_link(route, ids):
    key = "batch" if route == "documents" else "ids"
    return reverse(route) + "?" + urlencode({key: ",".join(map(str, ids))})


@login_required
@require_GET
@never_cache
def documents(request):
    return _library(request)


def _library(request, *, note_input=None):
    user = request.user
    docs, job, counts = queue_state(user)
    departments = list(department_groups(user))
    writable = {group.pk for group in departments}
    for group in departments:
        group.review_policy = (
            "local"
            if local_allowed(group)
            else "cloud"
            if group.name in settings.KQG_CLOUD_DEPARTMENTS
            else "restricted"
        )
    visible = Group.objects.filter(pk__in=docs.values("department_id")).order_by("name")
    chosen = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()[:120]
    group_id = request.GET.get("department", "")
    folder_id = request.GET.get("folder", "")
    folder = None
    if folder_id:
        if not re.fullmatch(r"[1-9][0-9]{0,17}", folder_id):
            raise Http404
        folder = get_object_or_404(FolderSource.objects.filter(department_filter(user)), pk=int(folder_id))
        docs = docs.filter(source_folder=folder)
    mine = request.GET.get("mine") == "1"
    batch_ids = _ids(request.GET["batch"]) if request.GET.get("batch") else []
    if batch_ids:
        docs = docs.filter(pk__in=batch_ids)
    if chosen in STATES:
        docs = docs.filter(status=chosen)
    else:
        chosen = ""
    if query:
        docs = docs.filter(filename__iregex=re.escape(query))
    if re.fullmatch(r"[1-9][0-9]{0,17}", group_id):
        docs = docs.filter(department_id=int(group_id))
    else:
        group_id = ""
    if mine:
        docs = docs.filter(owner=user)
    docs = (
        docs.only(
            "id",
            "filename",
            "status",
            "uploaded_at",
            "chunk_count",
            "owner_id",
            "department__name",
            "index_mode",
            "source_folder_id",
            "error",
        )
        .select_related("department")
        .annotate(
            has_markdown=Case(
                When(normalized_text="", then=Value(False)), default=Value(True), output_field=BooleanField()
            )
        )
        .order_by("-uploaded_at", "-pk")
    )
    mode, batch = configuration()
    pending = eligible_documents(user).filter(status="pending")
    if batch_ids:
        pending = pending.filter(pk__in=batch_ids)
    eligible_count = pending.count()
    filtered = bool(query or mine or chosen or group_id or batch_ids or folder)
    page = Paginator(docs, PAGE_SIZE).get_page(request.GET.get("page"))
    review_groups = {}
    for doc in page:
        doc.manageable = doc.department_id in writable and (user.is_superuser or doc.owner_id == user.pk)
        doc.local_review = local_allowed(doc.department)
        if doc.manageable and doc.local_review and doc.status == "review":
            review_groups.setdefault(doc.department.name, []).append(doc.pk)
        doc.extension = Path(doc.filename).suffix.lower()[1:6]
        if doc.status == "failed" and doc.manageable:
            # Never include raw provider errors, paths or filenames from logs.
            doc.failure_hint = (
                "Sprawdź połączenie z Ollamą i model indeksowania lub wybierz „Indeksuj bez AI”."
                if "ollam" in doc.error.lower() or "embedding" in doc.error.lower()
                else "Sprawdź plik źródłowy i ponów indeksowanie."
            )
    if (
        job
        and job.status == "failed"
        and batch_ids
        and job.document_ids
        and set(batch_ids).isdisjoint(job.document_ids)
    ):
        job = None
    return render(
        request,
        "knowledge/workbench_documents.html",
        {
            "step": 3 if batch_ids else (None if filtered or not departments else 1),
            "doc_page": page,
            "states": STATES,
            "query": query,
            "mine": mine,
            "batch_ids": batch_ids,
            "pending_ids": ",".join(map(str, batch_ids)),
            "review_groups": [
                (name, min(len(ids), MAX_FILES), _batch_link("documents_check", ids[:MAX_FILES]))
                for name, ids in review_groups.items()
                if len(ids) > 1
            ],
            "filter_groups": visible,
            "filter_group": group_id,
            "doc_filter": chosen,
            "filtered": filtered,
            "folder": folder,
            "job": job if job and job.acl_scope == scope_token(user) else None,
            "active": bool(job and job.status in ACTIVE),
            "counts": counts,
            "departments": departments,
            "pending_owned": bool(eligible_count),
            "eligible_count": eligible_count,
            "indexing_mode": mode,
            "batch_size": batch,
            "old_running": old_running(job),
            "max_files": MAX_FILES,
            "max_total_mib": BATCH_BYTES // (1024 * 1024),
            "max_file_mib": settings.MAX_UPLOAD_MB,
            "max_chars": MAX_DOCUMENT_CHARS,
            "extensions": ",".join(sorted(SUPPORTED)),
            "note_input": note_input,
        },
    )


def _upload_files(request):
    files = request.FILES.getlist("files") or request.FILES.getlist("file")
    note = request.POST.get("note", "").strip()
    if note:
        title = request.POST.get("title", "").strip()
        if files:
            raise ImportProblem("Wybierz pliki albo wpisz tekst w osobnym zgłoszeniu.")
        if not title or len(title) > 120 or any(c in title for c in "/\\\x00\r\n"):
            raise ImportProblem("Podaj tytuł do 120 znaków bez ukośników.")
        if len(note) > MAX_DOCUMENT_CHARS:
            raise ImportProblem("Tekst przekracza 500 000 znaków. Podziel go na części.")
        filename = title if title.lower().endswith((".txt", ".md")) else title + ".md"
        files = [SimpleUploadedFile(filename, note.encode(), content_type="text/markdown")]
    if not files:
        raise ImportProblem("Wybierz co najmniej jeden plik lub wklej tekst.")
    if len(files) > MAX_FILES or sum(f.size for f in files) > BATCH_BYTES:
        raise ImportProblem(
            f"Wybierz do {MAX_FILES} plików o łącznym rozmiarze do {BATCH_BYTES // (1024 * 1024)} MB."
        )
    return files


def _upload_error(request):
    # Return entered notes only in this private response, never in URLs, cookies or logs.
    if "note" in request.POST and not request.FILES:
        return _library(
            request,
            note_input={
                "title": request.POST.get("title", "")[:120],
                "note": request.POST["note"],
                "department": request.POST.get("department", ""),
            },
        )
    return redirect("documents")


@login_required
@never_cache
@require_POST
def documents_upload(request):
    group = choose_department(request.user, request.POST.get("department", ""))
    if group is None:
        messages.error(request, "Wybierz dział, do którego masz prawo dodawać dokumenty.")
        return _upload_error(request)
    try:
        files = _upload_files(request)
    except ImportProblem as exc:
        messages.error(request, str(exc))
        return _upload_error(request)

    accepted, duplicates = [], []
    for upload in files:
        try:
            doc, created = import_file(request.user, group, upload)
        except ImportProblem as exc:
            messages.warning(request, f"{upload.name}: {exc}")
        except (OSError, IntegrityError):
            logger.exception("Nie można zapisać pliku w bibliotece.")
            messages.error(request, f"{upload.name}: zapis się nie powiódł. Spróbuj ponownie.")
        else:
            if created:
                accepted.append(doc.pk)
            else:
                duplicates.append(doc.pk)
                messages.info(
                    request, f"{upload.name} ma tę samą treść co „{doc.filename}” w dziale {group.name}."
                )
    if duplicates:
        messages.info(request, f"Pominięto duplikaty: {len(duplicates)}.")
    if accepted:
        messages.success(request, f"Dodano do analizy: {len(accepted)}. Sprawdź treść przed zatwierdzeniem.")
        if not local_allowed(group) and len(accepted) == 1:
            return redirect("review_document", pk=accepted[0])
        return redirect(_batch_link("documents_check", accepted))
    if duplicates:
        return redirect(_batch_link("documents", duplicates))
    return _upload_error(request)


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def documents_check(request):
    ids = _ids(request.GET.get("ids", ""))
    docs = list(
        eligible_documents(request.user).filter(pk__in=ids).select_related("department").order_by("pk")
    )
    if len(docs) != len(ids) or len({d.department_id for d in docs}) != 1:
        raise Http404
    mode, batch = configuration()
    if request.method == "POST":
        selected = request.POST.getlist("selected")
        action = request.POST.get("action")
        try:
            if action not in ("start", "queue") or request.POST.get("confirmed") != "yes":
                raise ImportProblem("Potwierdź treść oraz dział przed dodaniem do bazy.")
            approved = approve_batch(
                request.user,
                selected,
                request.POST.get("index_mode"),
                ids,
                replacements=request.POST.getlist("replace"),
            )
        except (OSError, IntegrityError):
            messages.error(
                request, "Nie zapisano zmian. Sprawdź, czy pliki nadal istnieją i nie są duplikatami."
            )
        except ImportProblem as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Zatwierdzono: {len(approved)}. Dział: {docs[0].department.name}.")
            if mode == "auto" or (mode == "manual" and action == "start"):
                spawn_job(request, document_ids=approved)
            return redirect(_batch_link("documents", ids))
        return redirect(_batch_link("documents_check", ids))

    reviews = {r.document_id: r for r in KnowledgeReview.objects.filter(document_id__in=ids)}
    rows = []
    for doc in docs:
        row = {"doc": doc}
        review = reviews.get(doc.pk)
        if doc.status != "review":
            row["unavailable"] = True
        elif not local_allowed(doc.department) or (review and not is_local(review)):
            row["cloud"] = True
        else:
            try:
                data = preview(doc, request.user, review)
                if same_content(doc, data["text"]):
                    raise ImportProblem("Ta treść jest już w bazie lub w kolejce tego działu.")
                row.update(data)
                row.update(replacement_option(doc, request.user, data["version"], data["text"]))
            except ImportProblem as exc:
                row["error"] = str(exc)
            except OSError:
                row["error"] = "Brak dostępu do pliku. Dodaj go ponownie."
        rows.append(row)
    count = sum("token" in row for row in rows)
    models = model_inventory() if count else None
    return render(
        request,
        "knowledge/document_check.html",
        {
            "step": 2,
            "rows": rows,
            "ids": ",".join(map(str, ids)),
            "selectable": count,
            "group": docs[0].department,
            "models": models,
            "prefer_ai": bool(models and models.get("embed") and models.get("chat")),
            "indexing_mode": mode,
            "batch_size": batch,
            "back_to_batch": _batch_link("documents", ids),
        },
    )


@login_required
@require_GET
@never_cache
def document_text(request, pk):
    doc = get_object_or_404(
        Document.objects.filter(department_filter(request.user)).select_related("department"),
        pk=pk,
        status="ready",
    )
    return render(
        request,
        "knowledge/document_text.html",
        {
            "doc": doc,
            "chunks": doc.chunks.order_by("position").defer("vector"),
        },
    )


@login_required
@require_GET
@never_cache
def models_status(request):
    return JsonResponse(model_inventory(include_compute=True))


def spawn_job(request, document=None, *, retry=False, upgrade=False, document_ids=None):
    owner = request.user
    expire_queued(owner)
    scope = eligible_documents(owner)
    mode, batch = configuration()
    targets = [document.pk] if document is not None else (document_ids or [])
    if targets:
        scope = scope.filter(pk__in=targets)
    if len(targets) > batch:
        messages.info(request, f"Jedno zadanie obejmuje do {batch} plików. Pozostałe będą czekać w kolejce.")
    if active_job(owner):
        messages.info(request, "Indeksowanie już trwa. Oczekujące dokumenty pozostają w kolejce.")
        return False
    retry_failed = not targets and request.POST.get("retry_failed") == "on"
    states = ("pending", "failed") if retry_failed else (("failed",) if retry else ("pending",))
    if upgrade:
        states = ("ready",)
    if not scope.filter(status__in=states).exists():
        messages.info(request, "Nie ma dokumentów dostępnych do indeksowania w Twoim zakresie uprawnień.")
        return False
    try:
        with transaction.atomic():
            job = IndexingJob.objects.create(
                owner=owner,
                acl_scope=scope_token(owner),
                limit=min(batch, len(targets)) if targets else batch,
                retry_failed=retry_failed,
                document_ids=targets,
            )
            if retry and not scope.filter(status="failed").update(
                status="pending", index_mode="text" if request.POST.get("as_text") else document.index_mode
            ):
                raise ValueError("state changed")
    except IntegrityError:
        messages.info(request, "Indeksowanie już trwa. Oczekujące dokumenty pozostają w kolejce.")
        return False
    except ValueError:
        messages.info(request, "Ponowić można tylko nieudany dokument.")
        return False
    args = [
        sys.executable,
        str(settings.BASE_DIR / "manage.py"),
        "process_rag_queue",
        "--limit",
        str(job.limit),
        "--owner",
        str(owner.pk),
        "--job-id",
        str(job.pk),
    ]
    if upgrade:
        args += ["--upgrade"]
    if document is not None:
        args += ["--document-id", str(document.pk)]
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        subprocess.Popen(
            args,
            cwd=str(settings.BASE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
    except OSError:
        logger.exception("Nie można uruchomić kolejki dokumentów RAG (job=%s).", job.pk)
        IndexingJob.objects.filter(pk=job.pk, owner=owner, status="queued").update(
            status="failed", finished_at=timezone.now(), output="Nie udało się uruchomić procesu."
        )
        if retry and document is not None:
            scope.filter(status="pending").update(status="failed", index_mode=document.index_mode)
        messages.error(request, "Nie udało się uruchomić indeksowania. Spróbuj ponownie.")
        return False
    messages.success(request, "Uruchomiono zadanie indeksowania w tle.")
    return True


def start_after_approval(request, pk):
    """Called after commit; a launch failure must not undo the approval."""
    try:
        if configuration()[0] == "auto" or (
            configuration()[0] == "manual" and request.POST.get("start_now") == "yes"
        ):
            doc = eligible_documents(request.user).filter(pk=pk, status="pending").first()
            if doc is not None:
                spawn_job(request, doc)
    except Exception:
        logger.exception("Nie można automatycznie uruchomić zadania (document=%s).", pk)
        messages.warning(
            request, "Dokument zatwierdzono; automatyczny start nie powiódł się. Sprawdź kolejkę."
        )


@login_required
@require_POST
def documents_start(request):
    if request.POST.get("ids"):
        ids = _ids(request.POST["ids"])
        spawn_job(request, document_ids=ids)
        return redirect(_batch_link("documents", ids))
    spawn_job(request)
    return redirect("documents")


@login_required
@require_POST
def documents_upgrade(request, pk):
    doc = get_object_or_404(eligible_documents(request.user), pk=pk, status="ready")
    spawn_job(request, doc, upgrade=True)
    return redirect(_batch_link("documents", [pk]))


@login_required
@require_POST
def documents_retry(request, pk):
    doc = get_object_or_404(eligible_documents(request.user), pk=pk)
    if doc.status == "failed":
        spawn_job(request, doc, retry=True)
    else:
        messages.info(request, "Ponowić można tylko nieudany dokument.")
    return redirect(_batch_link("documents", [pk]))


@login_required
@require_POST
def documents_delete(request, pk):
    doc = get_object_or_404(
        Document.objects.filter(department_filter(request.user)).filter(
            **(
                {}
                if is_admin(request.user)
                else {"owner": request.user, "department__in": department_groups(request.user)}
            )
        ),
        pk=pk,
    )
    if (
        doc.status == "processing"
        or (doc.status == "pending" and IndexingJob.objects.filter(status__in=ACTIVE).exists())
        or IndexingJob.objects.filter(owner_id=doc.owner_id, status__in=ACTIVE).exists()
    ):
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
    return JsonResponse(
        {
            "counts": counts,
            "active": bool(job and job.status in ACTIVE),
            "job": (
                {
                    "id": job.pk,
                    "status": job.status,
                    "total": job.total,
                    "succeeded": job.succeeded,
                    "failed": job.failed_count,
                }
                if job and job.acl_scope == scope_token(request.user)
                else None
            ),
        }
    )


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def document_edit(request, pk):
    doc = get_object_or_404(
        eligible_documents(request.user), pk=pk, status="review", source_folder__isnull=True
    )
    ids = _ids(request.GET.get("ids", str(pk)))
    if pk not in ids:
        raise Http404
    back = _batch_link("documents_check", ids)
    try:
        review = KnowledgeReview.objects.filter(document=doc).first()
        data = preview(doc, request.user, review)
    except (OSError, ImportProblem):
        messages.error(request, "Nie można edytować tego dokumentu. Sprawdź plik i zasady działu.")
        return redirect(back)
    draft, token = data["text"], data["token"]
    if request.method == "POST":
        draft = request.POST.get("draft", "")
        token = request.POST.get("version", "")
        try:
            update_draft(request.user, doc, token, draft, reset=request.POST.get("action") == "reset")
        except ImportProblem as exc:
            messages.error(request, str(exc))
        except IntegrityError:
            messages.error(request, "W tym dziale jest już dokument o takiej treści.")
        except OSError:
            messages.error(request, "Nie można odczytać pliku. Odśwież podgląd.")
        else:
            messages.success(request, "Zapisano szkic. Przed indeksowaniem zatwierdź jego treść.")
            return redirect(back)
    return render(
        request,
        "knowledge/document_edit.html",
        {
            "doc": doc,
            "draft": draft,
            "version": token,
            "back": back,
            "max_chars": MAX_DOCUMENT_CHARS,
            "edited": data["edited"],
            "step": 2,
        },
    )

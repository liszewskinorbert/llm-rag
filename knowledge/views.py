# cpu_rag department ACL v1
import logging
import re
from urllib.parse import urlencode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q, Sum
from django.urls import reverse
from django.db import IntegrityError
from site_controls.visibility import get_display
from django.http import HttpResponseNotAllowed, FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from .models import Document, FolderSource, QueryLog
from django.views.decorators.cache import never_cache
from .department_acl import department_filter, department_groups, choose_department, require_admin, is_admin, visible_logs
from . import workbench_documents
from .text_search import search_text
from .ai_providers import AIProviderError

logger = logging.getLogger(__name__)

from .rag import ask_with_diagnostics
from .sync import resolve_folder, sync_folder


@login_required
@never_cache
def home(request):
    documents = Document.objects.filter(department_filter(request.user))
    ready = documents.filter(status="ready")
    selected = None
    raw_id = request.POST.get("document", request.GET.get("document", ""))
    if raw_id:
        if not re.fullmatch(r"[1-9][0-9]{0,17}", raw_id):
            raise Http404
        selected = get_object_or_404(ready.only("pk", "filename", "index_mode"), pk=int(raw_id))
        ready = ready.filter(pk=selected.pk)
    stats = ready.aggregate(total=Count("pk"), text=Count("pk", filter=Q(index_mode="text")))
    text_only = bool(stats["total"] and stats["total"] == stats["text"])
    context = {
        "selected_doc": selected, "ready_count": stats["total"], "text_count": stats["text"],
        "text_only": text_only, "use_text": text_only or request.POST.get("mode") == "text",
    }
    if request.method == 'POST' and request.POST.get('action') == 'ask':
        question = request.POST.get('question', '').strip()
        context['question'] = question[:1500]
        if not question or len(question) > 1500:
            messages.error(request, "Wpisz pytanie lub frazę o długości do 1500 znaków.")
        elif context["use_text"]:
            context["searched"] = True
            context["matches"] = search_text(request.user, question, document_id=selected.pk if selected else None)
        else:
            options = {"document_id": selected.pk} if selected else {}
            if request.user.is_staff and request.POST.get('rag_cloud_consent') == '1':
                options['cloud_consent'] = True
            if is_admin(request.user) and request.POST.get('rag_fresh') == '1':
                options.update(bypass_cache=True, detailed=True)
                context['rag_fresh'] = True
            try:
                context['answer'], context['sources'], context['diagnostics'] = ask_with_diagnostics(request.user, question, **options)
            except AIProviderError as exc:
                messages.error(request, f"{exc} Możesz wyszukać fragmenty bez AI.")
            except (PermissionError, PermissionDenied):
                messages.error(request, "Uprawnienia do dokumentów zmieniły się. Ponów pytanie.")
            except Exception:
                logger.exception("Nie udało się utworzyć odpowiedzi.")
                messages.error(request, "Nie udało się utworzyć odpowiedzi. Spróbuj wyszukiwania tekstowego lub skontaktuj się z administratorem.")
    return render(request, 'knowledge/home.html', context)


@login_required
def upload(request):
    return workbench_documents.documents_upload(request)


@login_required
def delete(request, pk):
    return workbench_documents.documents_delete(request, pk)


@login_required
@never_cache
def download_document(request, pk):
    visible = Document.objects.filter(department_filter(request.user))
    if not is_admin(request.user):
        visible = visible.filter(Q(owner=request.user) | Q(status__in=("ready", "superseded")))
    doc = get_object_or_404(visible.only("filename", "file"), pk=pk)
    try:
        stream = doc.file.open('rb')
    except (OSError, ValueError):
        raise Http404('Brak pliku.')
    response = FileResponse(stream, as_attachment=not doc.filename.lower().endswith(".pdf"), filename=doc.filename)
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@never_cache
def statistics(request):
    folders = FolderSource.objects.filter(department_filter(request.user)).select_related("department").annotate(
        draft_count=Count("documents", filter=Q(documents__status="review", documents__in=Document.objects.filter(
            department_filter(request.user)
        ))),
    ).order_by("department__name", "relative_path")
    context = {
        "folders": folders, "can_manage_folders": is_admin(request.user),
        "folder_departments": department_groups(request.user),
        "sync_enabled": bool(settings.RAG_SYNC_ROOT),
        "sync_root": settings.RAG_SYNC_ROOT if is_admin(request.user) else "",
    }
    if get_display(request).get("stats"):
        context.update(_statistics_summary(request))
    return render(request, "knowledge/stats.html", context)


def _statistics_summary(request):
    log_refs = QueryLog.objects.filter(owner=request.user).only("pk", "sources", "target_document_id")
    allowed_log_ids = [entry.pk for entry in visible_logs(request.user, log_refs)]
    logs = QueryLog.objects.filter(owner=request.user, pk__in=allowed_log_ids)
    stats = logs.aggregate(total=Count('id'), avg_ms=Avg('total_ms'), hits=Count('id', filter=Q(cache_hit=True)),
                           good=Count('id', filter=Q(feedback='good')), bad=Count('id', filter=Q(feedback='bad')))
    docs = Document.objects.filter(department_filter(request.user))
    totals = docs.aggregate(
        documents=Count("pk"), ready=Count("pk", filter=Q(status="ready")),
        chunks=Sum("chunk_count", filter=Q(status="ready"), default=0),
    )
    document_usage = {}
    for row in logs.only('sources'):
        for source in row.sources:
            key = source.get('document_id')
            if key is not None:
                document_usage[key] = document_usage.get(key, 0) + 1
    popular = [{"filename": name, "count": document_usage[pk]}
               for pk, name in docs.filter(pk__in=document_usage).values_list("pk", "filename")]
    popular.sort(key=lambda item: item['count'], reverse=True)
    return {
        'stats': stats, 'doc_count': totals["documents"], 'ready_count': totals["ready"],
        'chunk_count': totals["chunks"],
        'popular': popular[:20],
    }


@login_required
@never_cache
def history(request):
    """Deduplicate only within a question's scope, before splitting feedback tabs."""
    status = request.GET.get("status", "pending")
    if status not in ("pending", "rated", "all"):
        status = "pending"
    query = request.GET.get("q", "").strip()[:120]
    logs = QueryLog.objects.filter(owner=request.user).order_by("-created_at", "-pk")
    if query:
        logs = logs.filter(question__iregex=re.escape(query))

    # Do not keep full prompts, answers and citations for the entire archive in memory.
    seen, pending, rated = set(), [], []
    metadata = logs.only("pk", "question", "feedback", "sources", "target_document_id")
    for entry in visible_logs(request.user, metadata):
        key = (" ".join(entry.question.split()).casefold(), entry.target_document_id)
        if key in seen:
            continue
        seen.add(key)
        (rated if entry.feedback else pending).append(entry.pk)
    ids = rated if status == "rated" else pending + rated if status == "all" else pending
    page = Paginator(ids, 25).get_page(request.GET.get("page"))
    items = {q.pk: q for q in visible_logs(request.user, logs.filter(pk__in=page.object_list))}
    queries = [items[pk] for pk in page.object_list if pk in items]
    targets = {entry.target_document_id for entry in queries if entry.target_document_id}
    titles = dict(Document.objects.filter(department_filter(request.user), pk__in=targets)
                  .values_list("pk", "filename"))
    for entry in queries:
        entry.target_title = titles.get(entry.target_document_id)
    return render(request, "knowledge/history.html", {
        "queries": queries, "history_page": page, "query": query,
        "history_status": status, "pending_total": len(pending), "rated_total": len(rated),
    })


@login_required
def feedback(request, pk):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not any(visible_logs(request.user, QueryLog.objects.filter(pk=pk, owner=request.user))):
        raise Http404
    value = request.POST.get('feedback')
    if value not in ('good', 'bad'):
        messages.error(request, 'Wybierz prawidłową ocenę.')
    else:
        # Operacja atomowa: pierwsza ocena wygrywa, także przy dwóch
        # jednoczesnych żądaniach z przeglądarki.
        changed = QueryLog.objects.filter(
            pk=pk, owner=request.user, feedback=''
        ).update(feedback=value, feedback_note='')
        if changed:
            messages.success(request, 'Ocena została zatwierdzona i jest niezmienna.')
        else:
            get_object_or_404(QueryLog, pk=pk, owner=request.user)
            messages.info(request, 'Ta odpowiedź ma już zatwierdzoną ocenę. Nie można jej zmienić.')
    filters = {}
    if request.POST.get("status") in {"all", "rated"}:
        filters["status"] = request.POST["status"]
    if query := request.POST.get("q", "").strip()[:120]:
        filters["q"] = query
    if re.fullmatch(r"[1-9][0-9]{0,8}", request.POST.get("page", "")):
        filters["page"] = request.POST["page"]
    if filters:
        return redirect(reverse("history") + "?" + urlencode(filters))
    return redirect("history")


@login_required
def add_folder(request):
    require_admin(request.user)
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    relative = request.POST.get('relative_path', '').strip()
    if not relative or len(relative) > 300:
        messages.error(request, 'Podaj poprawną ścieżkę względną.')
    else:
        group = choose_department(request.user, request.POST.get('department', ''))
        if group is None:
            messages.error(request, 'Wybierz dział katalogu.')
            return redirect('statistics')
        folder = FolderSource(owner=request.user, department=group, relative_path=relative, recursive=request.POST.get('recursive')=='on')
        try:
            resolve_folder(folder)
            folder.save()
            messages.success(request, 'Dodano źródło. Użyj przycisku „Skanuj folder”, aby sprawdzić nowe pliki.')
        except IntegrityError:
            messages.error(request, 'Ten folder jest już skonfigurowany dla wybranego działu.')
        except (ValueError, OSError):
            messages.error(request, 'Sprawdź, czy folder istnieje w katalogu działu i nie jest dowiązaniem.')
    return redirect('statistics')


@login_required
def delete_folder(request, pk):
    require_admin(request.user)
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    folder = get_object_or_404(FolderSource, pk=pk)
    # Nie usuwaj dokumentów historycznych wraz z konfiguracją źródła.
    folder.delete()
    messages.success(request, 'Usunięto konfigurację folderu; dokumenty zachowano.')
    return redirect('statistics')


@login_required
def sync_folder_now(request, pk):
    require_admin(request.user)
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    folder = get_object_or_404(FolderSource, pk=pk)
    if not folder.enabled:
        messages.error(request, 'Źródło jest wyłączone.')
        return redirect('statistics')
    try:
        result = sync_folder(folder, defer_index=True)
        details = (f"Dodano: {result['added']}, zmieniono: {result['updated']}, "
                   f"bez zmian: {result['unchanged']}, duplikaty: {result['duplicates']}, do sprawdzenia: {result['queued']}.")
        if result['errors']:
            messages.warning(request, 'Synchronizacja z błędami. ' + details +
                             ' Pierwszy błąd: ' + result['errors'][0])
        else:
            messages.success(request, 'Skanowanie folderu zakończone. ' + details)
        if result["queued"]:
            return redirect(reverse("documents") + "?" + urlencode({"folder": folder.pk, "status": "review"}) + "#library")
    except Exception as exc:
        folder.last_error = str(exc)[:2000]
        folder.save(update_fields=['last_error'])
        messages.error(request, f'Błąd synchronizacji: {exc}')
    return redirect('statistics')

@login_required
@never_cache
def preview_document(request, pk):
    doc = get_object_or_404(Document.objects.filter(department_filter(request.user)), pk=pk)
    if doc.status != 'ready' or not doc.normalized_text:
        raise Http404('Brak przetworzonego tekstu. Dokument może wymagać ponownego indeksowania.')
    from django.http import HttpResponse
    response = HttpResponse(doc.normalized_text, content_type='text/markdown; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="document-{doc.pk}.md"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response



@login_required
@never_cache
def quality_dashboard(request):
    require_admin(request.user)
    from django.http import HttpResponseForbidden
    from .models import EvaluationCase, EvaluationResult
    if not request.user.is_staff:
        return HttpResponseForbidden('Dostęp wyłącznie dla administratora.')
    from .lab419 import lab
    extra = lab(request)
    if not isinstance(extra, dict):
        return extra
    cases = EvaluationCase.objects.filter(owner=request.user).select_related('expected_document').order_by('-created_at')
    results = EvaluationResult.objects.filter(case__owner=request.user).select_related('case')[:50]
    summary = results.aggregate(total=Count('id'), terms=Count('id', filter=Q(terms_passed=True)),
                                 sources=Count('id', filter=Q(source_passed=True)),
                                 avg_time=Avg('elapsed_ms'))
    statuses = Document.objects.filter(owner=request.user).values('status').annotate(count=Count('id')).order_by('status')
    return render(request, 'knowledge/quality.html', {**extra,
        'cases': cases, 'results': results, 'summary': summary,
        'documents': Document.objects.filter(owner=request.user).order_by('filename'),
        'statuses': statuses,
        'total_queries': QueryLog.objects.filter(owner=request.user).count(),
        'bad_queries': QueryLog.objects.filter(owner=request.user, feedback='bad').count(),
    })

@login_required
def quality_add_case(request):
    require_admin(request.user)
    from django.http import HttpResponseForbidden
    from .models import EvaluationCase
    if not request.user.is_staff:
        return HttpResponseForbidden('Dostęp wyłącznie dla administratora.')
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    question = request.POST.get('question', '').strip()[:1500]
    terms = request.POST.get('expected_terms', '').strip()[:1000]
    doc_id = request.POST.get('expected_document', '').strip()
    doc = None
    if doc_id:
        try:
            doc = Document.objects.get(owner=request.user, pk=int(doc_id))
        except (ValueError, Document.DoesNotExist):
            messages.error(request, 'Nieprawidłowy dokument.'); return redirect('quality_dashboard')
    if not question or not terms or not [t for t in terms.split(';') if t.strip()]:
        messages.error(request, 'Wypełnij pytanie i przynajmniej jedno oczekiwane słowo.')
    else:
        EvaluationCase.objects.create(owner=request.user, question=question,
            expected_terms=terms, expected_document=doc)
        messages.success(request, 'Dodano pytanie kontrolne. Uruchom testy poleceniem evaluate_rag.')
    return redirect('quality_dashboard')


@login_required
def start_indexing(request):
    return workbench_documents.documents_start(request)


@login_required
def indexing_status(request):
    return workbench_documents.documents_status(request)

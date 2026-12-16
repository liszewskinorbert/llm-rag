# cpu_rag department ACL v1
from pathlib import Path
from datetime import timedelta
import hashlib
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Avg, Count, Q
from django.utils import timezone
from django.db import transaction, IntegrityError
from django.http import HttpResponseNotAllowed, FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from .models import Document, FolderSource, QueryLog, IndexingJob
from django.views.decorators.cache import never_cache
from .department_acl import department_filter, department_groups, choose_department, require_admin, is_admin, visible_logs, scope_token
from . import workbench_documents

from .rag import ALLOWED, ask_with_diagnostics
from .sync import resolve_folder, sync_folder


@login_required
@never_cache
def home(request):
    documents = Document.objects.filter(department_filter(request.user))
    context = {
        'documents': documents.order_by('-uploaded_at'),
        'pending_count': documents.filter(status='pending').count(),
        'failed_count': documents.filter(status='failed').count(),
        'index_job': IndexingJob.objects.filter(owner=request.user).first(),
    }
    if request.method == 'POST' and request.POST.get('action') == 'ask':
        question = request.POST.get('question', '').strip()[:1500]
        context['question'] = question
        if question:
            try:
                options = {}
                # Explicit approval for this request only; never trust the POST for staff permissions.
                if request.user.is_staff and request.POST.get('rag_cloud_consent') == '1':
                    options['cloud_consent'] = True
                if is_admin(request.user) and request.POST.get('rag_fresh') == '1':
                    options.update(bypass_cache=True, detailed=True)
                    context['rag_fresh'] = True
                context['answer'], context['sources'], context['diagnostics'] = ask_with_diagnostics(request.user, question, **options)
            except Exception as exc:
                messages.error(request, f'Nie udało się wygenerować odpowiedzi: {exc}')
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
    doc = get_object_or_404(Document.objects.filter(department_filter(request.user)), pk=pk)
    try:
        stream = doc.file.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('Brak pliku.')
    return FileResponse(stream, as_attachment=False, filename=doc.filename)


@login_required
@never_cache
def statistics(request):
    allowed_log_ids = [entry.pk for entry in visible_logs(request.user, QueryLog.objects.filter(owner=request.user))]
    logs = QueryLog.objects.filter(owner=request.user, pk__in=allowed_log_ids)
    stats = logs.aggregate(total=Count('id'), avg_ms=Avg('total_ms'), hits=Count('id', filter=Q(cache_hit=True)),
                           good=Count('id', filter=Q(feedback='good')), bad=Count('id', filter=Q(feedback='bad')))
    docs = Document.objects.filter(department_filter(request.user))
    document_usage = {}
    for row in logs.only('sources'):
        for source in row.sources:
            key = source.get('document_id')
            if key is not None:
                document_usage[key] = document_usage.get(key, 0) + 1
    popular = [{'filename': name, 'count': document_usage.get(pk, 0)} for pk, name in docs.values_list('pk','filename')]
    popular.sort(key=lambda item: item['count'], reverse=True)
    return render(request, 'knowledge/stats.html', {
        'stats': stats, 'doc_count': docs.count(), 'ready_count': docs.filter(status='ready').count(),
        'chunk_count': sum(d.chunk_count for d in docs.filter(status='ready')),
        'popular': popular[:20],
        'folders': FolderSource.objects.filter(department_filter(request.user)).select_related('department'),
        'can_manage_folders': is_admin(request.user),
        'folder_departments': department_groups(request.user),
        'sync_enabled': bool(settings.RAG_SYNC_ROOT),
        'sync_root': settings.RAG_SYNC_ROOT if is_admin(request.user) else '',
    })


@login_required
@never_cache
def history(request):
    """Domyślnie pokazuj tylko nieocenione; ocenione są dostępne osobno.

    Zachowujemy wszystkie oceny w DB, a duplikaty historyczne scalane są
    przed podziałem na zakładki (zawsze najnowsza wersja pytania).
    """
    status = request.GET.get('status', 'pending')
    if status not in ('pending', 'rated', 'all'):
        status = 'pending'

    logs = QueryLog.objects.filter(owner=request.user).order_by('-created_at', '-pk')
    seen = set()
    pending = []
    rated = []
    for entry in visible_logs(request.user, logs):
        normalized = ' '.join(entry.question.split()).casefold()
        if normalized in seen:
            continue
        seen.add(normalized)
        if entry.feedback:
            rated.append(entry)
        else:
            pending.append(entry)

    if status == 'rated':
        queries = rated[:100]
    elif status == 'all':
        queries = (pending + rated)[:100]
    else:
        queries = pending[:100]

    return render(request, 'knowledge/history.html', {
        'queries': queries,
        'history_status': status,
        'pending_total': len(pending),
        'rated_total': len(rated),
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
    return redirect('history')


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
            messages.success(request, 'Dodano katalog. Indeksowanie uruchom poleceniem sync_rag_folders.')
        except Exception as exc:
            messages.error(request, f'Nie można dodać katalogu: {exc}')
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
                   f"bez zmian: {result['unchanged']}, w kolejce: {result['queued']}, usunięto: {result['deleted']}.")
        if result['errors']:
            messages.warning(request, 'Synchronizacja z błędami. ' + details +
                             ' Pierwszy błąd: ' + result['errors'][0])
        else:
            messages.success(request, 'Skanowanie folderu zakończone. ' + details + ' Aby utworzyć embeddingi uruchom process_rag_queue.')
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

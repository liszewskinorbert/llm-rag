import logging
import time
from django.utils import timezone
from . import conflict_resolution as resolution
from . import review_convergence as convergence
from . import automatic_questions

logger = logging.getLogger(__name__)
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from .models import Document, KnowledgeReview, SharedCloudAIConfiguration
from .document_import import ImportProblem, inspect_source, is_local, local_allowed
from .indexing_queue import configuration
from .workbench_documents import _batch_link, start_after_approval
from .ai_providers import AIProviderError
from .department_acl import department_filter, is_admin
from .knowledge_review import analyze, blocked, cloud, digest, file_hash, policy, screen
from .ingestion import prepare_document


@login_required
@never_cache
@require_http_methods(['GET','POST'])
def review_document(request, pk):
    doc=get_object_or_404(Document.objects.filter(department_filter(request.user)),pk=pk)
    if doc.owner_id!=request.user.pk and not is_admin(request.user):
        raise PermissionDenied
    review=KnowledgeReview.objects.filter(document=doc).first()
    if request.method == 'GET' and doc.status == 'review' and local_allowed(doc.department) and (not review or is_local(review)):
        return redirect(_batch_link('documents_check', [doc.pk]))
    if request.method=='POST':
        action=request.POST.get('action')
        started=time.perf_counter()
        logger.debug('KQG: START | operacja=%s | dokument ID=%s',action,pk)
        try:
            if doc.status in ('processing','pending','superseded'):
                raise ValidationError('Dokument znajduje się w kolejce lub trwa indeksowanie.')
            if action not in ('keep_related','clear_resolution','resolve_question') and request.POST.get('consent')!='yes':
                raise ValidationError('Potwierdź dopuszczenie treści do przetwarzania w OpenAI.')
            policy(doc,request.user)
            if is_local(review) and action != "analyze":
                raise ValidationError("Najpierw wykonaj analizę zgodną z bieżącą polityką działu.")
            if action in ('keep_related','merge_related','clear_resolution'):
                if not review or review.source_hash!=file_hash(doc) or review.validated_hash!=digest(review.draft):
                    raise ValidationError('Najpierw zweryfikuj aktualny dokument.')
                if request.POST.get('revision')!=review.updated_at.isoformat():
                    raise ValidationError('Raport zmienił się. Odśwież stronę.')
                if request.POST.get('confirmed')!='yes':
                    raise ValidationError('Potwierdź wybraną operację.')
                key=request.POST.get('candidate_id','')
                if not key.isascii() or not key.isdecimal() or len(key)>10:
                    raise ValidationError('Nieprawidłowy identyfikator dokumentu.')
                kind=resolution.classification(review.report,key)
                original_report=review.report
                old_draft=review.draft
                draft=old_draft
                if action=='clear_resolution':
                    if key not in review.report.get('resolutions',{}):
                        raise ValidationError('Brak zapisanej decyzji.')
                    if review.report['resolutions'][key].get('action')=='merge':
                        raise ValidationError('Aby cofnąć scalanie, przywróć treść sprzed scalenia z historii i sprawdź ponownie.')
                    from copy import deepcopy
                    report=deepcopy(review.report)
                    report['resolutions'].pop(key)
                    other=None
                else:
                    other=resolution.target(doc,request.user,int(key))
                    version=resolution.fingerprint(other)
                    if version!=review.report.get('candidate_versions',{}).get(key) or review.report.get('draft_hash')!=digest(draft):
                        raise ValidationError('Brak aktualnych danych porównania. Ponów analizę OpenAI.')
                    if action=='keep_related':
                        if kind not in resolution.KEEP or int(key) in review.report.get('exact_ids',[]):
                            raise ValidationError('Tej klasyfikacji nie można zaakceptować jako współistnienia.')
                        explanation=request.POST.get('explanation','').strip()
                        if not explanation or len(explanation)>2000:
                            raise ValidationError('Podaj krótkie uzasadnienie zachowania obu dokumentów.')
                        from copy import deepcopy
                        report=deepcopy(review.report)
                        decision={'action':'keep','classification':kind,'explanation':explanation}
                    else:
                        if kind not in resolution.MERGE or not resolution.merge_allowed(doc,request.user,other):
                            raise PermissionDenied('Brak uprawnienia do scalenia tych dokumentów.')
                        if any(d['action']=='merge' for d in resolution.active_decisions(review.report).values()):
                            raise ValidationError('Najpierw zakończ poprzednie scalanie.')
                        policy(other,request.user)
                        screen(other.normalized_text)
                        sources={'current':old_draft,'related':other.normalized_text}
                        result=cloud(doc,request.user,'Scal dwa dokumenty w jeden spójny Markdown. Usuń wyłącznie powtórzenia. Zachowaj wszystkie unikalne fakty, warunki, liczby, wyjątki, kroki i tabele. Jeżeli występuje konflikt, jawnie oznacz go, nie rozstrzygaj samodzielnie.',{'merge_sources':sources})
                        draft=result.get('markdown')
                        if not isinstance(draft,str) or not draft.strip():
                            raise ValidationError('Brak scalonej treści.')
                        screen(draft)
                        coverage=cloud(doc,request.user,'Sprawdź, czy scalony dokument zachowuje wszystkie unikalne informacje obu źródeł, bez nowych niepotwierdzonych faktów i nierozwiązanych sprzeczności. complete=true tylko gdy wszystkie warunki spełniono.',{'coverage_sources':sources,'merged':draft})
                        if coverage.get('complete') is not True or not isinstance(coverage.get('reason'),str):
                            raise ValidationError('Kontrola kompletności scalenia nie powiodła się. Oryginały zachowano.')
                        report=analyze(doc,request.user,draft,forced_ids=(int(key),))
                        decision={'action':'merge','classification':kind,'coverage_verified':True,'explanation':coverage['reason']}
                    decision.update({'draft_hash':digest(draft),'candidate_version':version,'user_id':request.user.pk,'timestamp':timezone.now().isoformat()})
                    if not resolution.valid_decision(report,key,decision):
                        raise ValidationError('Ponowna analiza nie pozwala rozstrzygnąć podobieństwa. Oryginały zachowano.')
                    report.setdefault('resolutions',{})[key]=decision
                with transaction.atomic():
                    current=Document.objects.select_for_update().get(pk=pk)
                    fresh=KnowledgeReview.objects.select_for_update().get(pk=review.pk)
                    if current.status in ('pending','processing','superseded') or file_hash(current)!=review.source_hash or fresh.updated_at!=review.updated_at:
                        raise ValidationError('Stan dokumentu zmienił się.')
                    resolution.assert_fresh(current,report,lock=True)
                    review.history.append({'draft':old_draft,'report':original_report,'action':action,'candidate_id':key,'user_id':request.user.pk,'timestamp':timezone.now().isoformat()})
                    review.draft=draft; review.report=report; review.validated_hash=digest(draft); review.approved_hash=''; review.save()
                messages.success(request,'Decyzja zapisana. Sprawdź raport i zatwierdź dokument. Oryginały pozostają zachowane.')
            elif action=='analyze':
                source=file_hash(doc)
                if request.POST.get("source_hash") and request.POST["source_hash"] != source:
                    raise ValidationError("Plik zmienił się od podglądu. Sprawdź go jeszcze raz.")
                if review and request.POST.get("revision") and request.POST["revision"] != review.updated_at.isoformat():
                    raise ValidationError("Wersja zmieniła się. Sprawdź ponownie treść przed analizą.")
                original,_=prepare_document(doc.file.path)
                draft=review.draft if review and review.source_hash==source else original
                report=analyze(doc,request.user,draft)
                if source!=file_hash(doc): raise ValidationError('Plik zmienił się podczas analizy.')
                with transaction.atomic():
                    current=Document.objects.select_for_update().get(pk=pk)
                    if current.status in ('pending','processing','superseded') or current.file.name!=doc.file.name: raise ValidationError('Stan dokumentu zmienił się.')
                    if review:
                        if KnowledgeReview.objects.select_for_update().get(pk=review.pk).updated_at != review.updated_at: raise ValidationError('Raport zmienił się.')
                        review.history.append({'draft':review.draft,'report':review.report,'source_hash':review.source_hash})
                    else: review=KnowledgeReview(document=doc,history=[])
                    review.original=original; review.draft=draft; review.source_hash=source; review.report=report
                    review.approved_hash=''; review.validated_hash=digest(draft); review.save()
            elif action in ('merge','cleanup','validate','approve','resolve_question','auto_resolve_questions'):
                if not review or review.source_hash!=file_hash(doc): raise ValidationError('Najpierw przeanalizuj aktualny plik.')
                if request.POST.get('revision')!=review.updated_at.isoformat(): raise ValidationError('Raport zmienił się. Odśwież stronę.')
                if action=='auto_resolve_questions':
                    if request.POST.get('confirmed')!='yes' or review.validated_hash!=digest(review.draft):
                        raise ValidationError('Potwierdź automatyczne rozstrzygnięcie zapisanej i zweryfikowanej wersji.')
                    if not convergence.clean_output(review.draft):
                        raise ValidationError('Najpierw uporządkuj dokument: zawiera sekcje raportów lub pytań.')
                    # No candidate lookup, embedding generation, rewrite or queue changes here.
                    try:
                        report, closed, remaining = automatic_questions.resolve(
                            review.report, review.draft,
                            lambda task, payload: cloud(doc, request.user, task, payload),
                            request.user.pk, timezone.now().isoformat())
                    except ValueError as exc:
                        raise ValidationError(str(exc)) from exc
                    with transaction.atomic():
                        current=Document.objects.select_for_update().get(pk=pk)
                        fresh=KnowledgeReview.objects.select_for_update().get(pk=review.pk)
                        if (fresh.updated_at!=review.updated_at or fresh.draft!=review.draft
                                or fresh.validated_hash!=digest(review.draft)
                                or current.status in ('pending','processing','superseded')
                                or file_hash(current)!=review.source_hash):
                            raise ValidationError('Stan dokumentu zmienił się. Odśwież stronę.')
                        review.history.append({'draft':review.draft,'report':review.report,'action':action,'user_id':request.user.pk,'timestamp':timezone.now().isoformat()})
                        review.report=report; review.approved_hash=''; review.save()
                    logger.info('KQG: automatyczne rozstrzygnięcie | zamknięto=%s | otwarte=%s',closed,remaining)
                    messages.success(request,f'Zamknięto automatycznie: {closed}. Pozostałe otwarte: {remaining}. Treść dokumentu nie została zmieniona. Kontrola podobieństw i końcowa akceptacja nadal obowiązują.')
                    return redirect('review_document',pk=pk)
                if action=='resolve_question':
                    if not request.user.is_superuser:
                        raise PermissionDenied('Ręczne rozstrzygnięcie pytania wymaga administratora.')
                    if request.POST.get('confirmed')!='yes' or review.validated_hash!=digest(review.draft):
                        raise ValidationError('Potwierdź decyzję dotyczącą zapisanej i zweryfikowanej wersji.')
                    try:
                        st=convergence.confirm_issue(convergence.state(review.report), request.POST.get('issue_id',''), review.draft, request.POST.get('evidence',''), request.POST.get('explanation',''), request.user.pk)
                    except ValueError as exc:
                        raise ValidationError(str(exc)) from exc
                    with transaction.atomic():
                        current=Document.objects.select_for_update().get(pk=pk)
                        fresh=KnowledgeReview.objects.select_for_update().get(pk=review.pk)
                        if fresh.updated_at!=review.updated_at or current.status in ('pending','processing','superseded') or file_hash(current)!=review.source_hash:
                            raise ValidationError('Stan dokumentu zmienił się.')
                        review.history.append({'draft':review.draft,'report':review.report,'action':'resolve_question','user_id':request.user.pk,'timestamp':timezone.now().isoformat()})
                        review.report=convergence.attach(review.report,st)
                        review.approved_hash=''; review.save()
                    messages.success(request,'Pytanie rozstrzygnięto ręcznie na podstawie treści. Pozostałe blokady nadal obowiązują.')
                    return redirect('review_document',pk=pk)
                if action=='approve':
                    if ('draft' in request.POST and request.POST['draft'].replace('\r\n','\n') != review.draft.replace('\r\n','\n')) or any(v.strip() for k,v in request.POST.items() if k.startswith('field_')):
                        raise ValidationError('Najpierw zapisz zmiany i ponownie zweryfikuj treść.')
                    if not convergence.clean_output(review.draft):
                        raise ValidationError('Usuń sekcje raportów i pytań z treści dokumentu, używając porządkowania.')
                    if blocked(review.report) or review.validated_hash!=digest(review.draft): raise ValidationError('Pozostały braki lub konflikty; ponów weryfikację.')
                    resolution.assert_fresh(doc,review.report)
                    # Re-evaluate against latest knowledge immediately before approval.
                    report=analyze(doc,request.user,review.draft)
                    previous_updated=review.updated_at
                    review.history.append({'draft':review.draft,'report':review.report,'action':'approval_check'}); review.report=report
                    review.approved_hash='' if blocked(report) else digest(review.draft)
                    with transaction.atomic():
                        current=Document.objects.select_for_update().get(pk=pk)
                        if current.status in ('pending','processing','superseded') or file_hash(current)!=review.source_hash or KnowledgeReview.objects.select_for_update().get(pk=review.pk).updated_at!=previous_updated: raise ValidationError('Stan dokumentu zmienił się.')
                        if review.approved_hash:
                            resolution.assert_fresh(current,report,lock=True)
                        review.save()
                        if review.approved_hash:
                            current.status='pending'; current.error=''; current.save(update_fields=['status','error'])
                            transaction.on_commit(lambda: start_after_approval(request, pk))
                    messages.info(request,'Dokument dodany do kolejki.' if review.approved_hash else 'Wykryto nierozwiązane braki lub podobieństwa.')
                    if review.approved_hash:
                        return redirect(_batch_link("documents", [pk]))
                    return redirect('review_document',pk=pk)
                draft=request.POST.get('draft','').replace('\r\n','\n').strip()
                if not draft: raise ValidationError('Treść nie może być pusta.')
                screen(draft)
                st=convergence.state(review.report)
                if action in ('merge','cleanup'):
                    max_cycles,_=convergence.configuration()
                    if st['cycles']>=max_cycles:
                        raise ValidationError('Osiągnięto limit automatycznych scaleń. Popraw tekst ręcznie i zweryfikuj go albo poproś administratora o rozstrzygnięcie pytań.')
                    open_issues=[i for i in st['issues'] if i['status']=='open']
                    answers=[{'id':f['id'],'question':f['question'],'answer':request.POST.get('field_'+str(i),'').strip()} for i,f in enumerate(open_issues)] if action=='merge' else []
                    if action=='merge' and not any(a['answer'] for a in answers):
                        raise ValidationError('Wpisz przynajmniej jedno uzupełnienie.')
                    st=convergence.record_answers(st,answers,request.user.pk)
                    sources={'original':review.original,'current':draft,'confirmed_answers':[{'id':i['id'],'question':i['question'],'answers':i['answers']} for i in st['issues'] if i['answers']]}
                    result=cloud(doc,request.user,convergence.REWRITE_TASK,{'merge_sources':sources})
                    draft=result.get('markdown')
                    if not convergence.clean_output(draft):
                        raise ValidationError('AI nie utworzyło czystego dokumentu. Zachowano poprzednią treść.')
                    screen(draft)
                    coverage=cloud(doc,request.user,'Oceń czy wynik zachował wszystkie aktualne, potwierdzone fakty, kroki i ograniczenia źródeł oraz najnowsze odpowiedzi autora. Nie wymagaj zachowania powtórzeń, raportów, pytań ani zapisów jawnie zastąpionych. Nie wymagaj rozstrzygnięcia już istniejącego konfliktu, ale nie pozwól go ukryć. complete=true tylko gdy nie utracono wiedzy i nie dodano niepotwierdzonych faktów.',{'coverage_sources':sources,'merged':draft})
                    if coverage.get('complete') is not True:
                        raise ValidationError('Kontrola zachowania wiedzy nie powiodła się. Poprzednia treść pozostaje zachowana.')
                    st['cycles']+=1
                report=analyze(doc,request.user,draft,review_state=st)
                with transaction.atomic():
                    current=Document.objects.select_for_update().get(pk=pk)
                    fresh=KnowledgeReview.objects.select_for_update().get(pk=review.pk)
                    if fresh.updated_at!=review.updated_at or current.status in ('pending','processing','superseded') or file_hash(current)!=review.source_hash: raise ValidationError('Stan dokumentu zmienił się.')
                    review.history.append({'draft':review.draft,'report':review.report,'action':action})
                    review.draft=draft; review.report=report; review.validated_hash=digest(draft); review.approved_hash=''; review.save()
            else: raise ValidationError('Nieznana operacja.')
            messages.success(request,'Analiza zakończona. Sprawdź raport oraz treść.')
        except PermissionDenied:
            logger.warning('KQG: odmowa dostępu | dokument ID=%s',pk)
            raise
        except ValidationError as exc:
            logger.info("KQG: walidacja | dokument ID=%s", pk)
            messages.error(request, " ".join(exc.messages))
            if action in ("merge", "cleanup", "validate", "approve") and review and "draft" in request.POST:
                return _review_page(request, doc, review, preserve_input=True)
        except (AIProviderError, ImportProblem) as exc:
            messages.error(request, str(exc))
            if review and "draft" in request.POST:
                return _review_page(request, doc, review, preserve_input=True)
        except Exception:
            logger.exception('KQG: błąd | dokument ID=%s | operacja=%s',pk,action)
            messages.error(request,'Nie udało się przeprowadzić operacji. Spróbuj ponownie lub skontaktuj się z administratorem.')
        finally:
            logger.debug('KQG: KONIEC | operacja=%s | czas=%.2f s',action,time.perf_counter()-started)
        return redirect('review_document',pk=pk)
    return _review_page(request, doc, review)


def _review_page(request, doc, review, *, preserve_input=False):
    """Show the current step and any blocker before asking for cloud consent."""
    provider_issue = ""
    readonly = doc.status in ("pending", "processing", "superseded")
    source_hash, extracted, notes = "", "", []
    try:
        policy(doc, request.user)
    except PermissionDenied as exc:
        provider_issue = str(exc)
    if not provider_issue and not SharedCloudAIConfiguration.objects.filter(
        pk=1, is_active=True, llm_provider="openai"
    ).exclude(openai_key_ciphertext="").exists():
        provider_issue = "Brakuje aktywnego profilu OpenAI z kluczem. Poproś administratora o jego konfigurację."
    try:
        if not doc.file:
            raise OSError
        source_hash = file_hash(doc)
        if not review or review.source_hash != source_hash or is_local(review):
            if is_local(review) and review.source_hash == source_hash:
                extracted = review.draft
            else:
                extracted, meta = inspect_source(doc.file.path)
                notes = meta["notes"]
            screen(extracted)
    except (OSError, ImportProblem, ValidationError) as exc:
        if isinstance(exc, ValidationError):
            provider_issue = " ".join(exc.messages)
            extracted = ""
        else:
            provider_issue = str(exc) if isinstance(exc, ImportProblem) else "Nie można odczytać pliku źródłowego."

    reasons = resolution.reasons(review.report) if review else []
    if review:
        try:
            resolution.assert_fresh(doc, review.report)
        except ValidationError:
            reasons.append("Dokument powiązany został zmieniony. Ponów analizę.")
        if not convergence.clean_output(review.draft):
            reasons.append("Dokument zawiera sekcje raportów lub pytań. Uporządkuj go przed indeksowaniem.")
        if review.validated_hash != digest(review.draft):
            reasons.append("Treść wymaga ponownej weryfikacji.")
    current = bool(review and not is_local(review) and review.source_hash == source_hash)
    st = convergence.state(review.report) if current else None
    issues = [i for i in st["issues"] if i["status"] == "open"] if st else []
    max_cycles, _ = convergence.configuration()
    draft = review.draft if current else extracted
    if preserve_input and current and request.POST.get("revision") == review.updated_at.isoformat():
        draft = request.POST.get("draft", draft)
        for i, issue in enumerate(issues):
            issue["submitted"] = request.POST.get(f"field_{i}", "")
    return render(request, "knowledge/review_document.html", {
        "doc": doc, "review": review, "current": current, "step": 3 if readonly else 2,
        "blocked": not current or bool(reasons), "block_reasons": reasons,
        "comparison_rows": resolution.rows(doc, request.user, review) if current else [],
        "review_state": st, "open_issues": issues, "max_cycles": max_cycles,
        "cycle_limit": bool(st and st["cycles"] >= max_cycles),
        "indexing_mode": configuration()[0], "draft": draft, "source_hash": source_hash,
        "provider_issue": provider_issue, "notes": notes, "readonly": readonly,
        "back": _batch_link("documents", [doc.pk]),
    })

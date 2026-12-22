"""Seria lokalna w osobnym procesie. Bez zgód chmurowych w żądaniach HTTP."""
import os
import subprocess
import sys
import time
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.http import Http404, JsonResponse
from django.shortcuts import redirect
from site_controls.models import SiteDisplay
from . import __version__
from .benchmark import BenchmarkRun, canonical_hash, snapshot, previous, generate, manual, execute
from .natural419 import natural
from .retrieval419 import MODE, eligible, execute_search

ACTIVE = ('queued','web','stopping')
STALE = 1200


def start(request, runs, base=None):
    kind = request.POST.get('kind','natural')
    limit = request.POST.get('limit','20')
    builders = {'natural': natural, 'robust':natural, 'gaps':generate, 'manual':manual}
    if kind not in builders or limit not in ('5','10','20','50','100','200'):
        raise Http404
    docs, corpus, cfg = snapshot(request.user)
    if base and (base.state!='done' or base.corpus!=corpus):
        messages.error(request,'Seria nieukończona lub zmienił się indeks.')
        return redirect(request.path)
    if not docs.exists():
        messages.error(request,'Brak gotowych dokumentów dla modelu embeddingów.')
        return redirect(request.path)
    if not base and kind=='robust' and int(limit)>20:
        messages.error(request,'Odporność językowa obejmuje maksymalnie 20 pytań bazowych. Wybierz 5, 10 lub 20.')
        return redirect(request.path)
    cases = base.cases if base else builders[kind](request.user if kind=='manual' else docs,int(limit))
    retrieval = base.config.get('mode') == MODE if base else request.POST.get('retrieval') == '1'
    if retrieval:
        cases = [case for case in cases if eligible(case)]
    if kind=='robust' and not base:
        from .robustness import expand
        cases=expand(cases)
    allowed = set(docs.values_list('pk',flat=True))
    if not cases or any(c['doc'] and c['doc'] not in allowed for c in cases):
        messages.error(request,'Brak odpowiednich wzorców lub źródeł. Sprawdź indeks albo dodaj pytania ręczne.')
        return redirect(request.path)
    cfg.update(mode=MODE if retrieval else 'Ollama',version=__version__,heartbeat=time.time())
    label = request.POST.get('label','').strip()[:80] or ('Powtórka #'+str(base.pk) if base else __version__+' · '+('Odporność językowa' if kind=='robust' else cases[0]['kind']))
    with transaction.atomic():
        # Pierwszy zapis serializuje równoległe kliknięcia w SQLite i PostgreSQL.
        if not SiteDisplay.objects.filter(pk=1,quality_lab=True).update(quality_lab=F('quality_lab')):
            raise Http404
        active=runs.filter(state__in=ACTIVE).first()
        if active and time.time()-active.config['heartbeat'] < STALE:
            messages.info(request,'Seria jest już uruchomiona.')
            return redirect(f'{request.path}?run={active.pk}')
        if active:
            runs.filter(pk=active.pk).update(state='stopped')
        run=BenchmarkRun.objects.create(owner=request.user,config=cfg,state='queued',label=label,
            corpus=corpus,cases=cases,suite=canonical_hash([MODE, cases] if retrieval else cases))
        base=base or previous(run)
        if base:
            run.baseline=base.pk
            run.save(update_fields=['baseline'])
    try:
        subprocess.Popen([sys.executable,str(settings.BASE_DIR/'manage.py'),'rag419_worker',str(run.pk)],
            cwd=str(settings.BASE_DIR),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,close_fds=True,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else 0)
    except OSError:
        runs.filter(pk=run.pk,state='queued').update(state='stopped')
        messages.error(request,'Nie udało się uruchomić procesu. Sprawdź środowisko Pythona.')
    return redirect(f'{request.path}?run={run.pk}')


def control(request,runs,run):
    action=request.POST.get('action')
    if action=='start':
        return start(request,runs)
    if not run:
        raise Http404
    if action=='repeat':
        return start(request,runs,run)
    if action=='stop':
        runs.filter(pk=run.pk,state='queued').update(state='stopped')
        runs.filter(pk=run.pk,state='web').update(state='stopping')
        return redirect(f'{request.path}?run={run.pk}')
    if request.GET.get('progress')=='1':
        n=len(run.rows)
        remaining=len(run.cases)-n
        seconds=round(remaining*sum(x['elapsed'] for x in run.rows)/n/1000) if n else None
        return JsonResponse(dict(n=n,total=len(run.cases),seconds=seconds,state=run.state,
            stale=time.time()-run.config.get('heartbeat',time.time())>STALE))
    raise Http404


def work(pk):
    qs=BenchmarkRun.objects.filter(pk=pk)
    if not qs.filter(state='queued',config__mode__in=['Ollama', MODE]).update(state='web'):
        return
    run=qs.get()
    final='stopped'
    try:
        for case in run.cases:
            if not qs.filter(state='web').exists():
                run.config['notice']='Zatrzymano na życzenie.'
                return
            user=get_user_model().objects.filter(pk=run.owner_id,is_active=True,is_superuser=True,is_staff=True).first()
            if not user or not SiteDisplay.objects.filter(pk=1,quality_lab=True).exists():
                run.config['notice']='Brak uprawnień lub wyłączono panel.'
                return
            _,version,current=snapshot(user)
            if version!=run.corpus or any(run.config.get(k)!=v for k,v in current.items()):
                run.config['notice']='Zmiana konfiguracji lub indeksu.'
                return
            row = execute_search(user, case) if run.config['mode'] == MODE else execute(user,case,cloud=False)
            run.rows.append(row)
            run.config['heartbeat']=time.time()
            if not qs.filter(state__in=('web','stopping')).update(rows=run.rows,config=run.config):
                return
            if len(run.rows)>=3 and all(x['error'] for x in run.rows[-3:]):
                run.config['notice']='Trzy kolejne błędy. Sprawdź Ollamę.'
                return
        if snapshot(user)[1]==run.corpus:
            final='done'
    except Exception as exc:
        run.config['notice']='Przerwano serię. '+type(exc).__name__
        raise
    finally:
        qs.filter(state__in=('web','stopping')).update(state=final,config=run.config)

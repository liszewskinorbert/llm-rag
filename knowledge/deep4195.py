"""Only the CLI starts a local DeepEval worker. Imports stay optional for Django."""
import json
import logging
import shutil
from contextlib import suppress
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from statistics import mean
from django.conf import settings
from django.utils import timezone
from django.core.management.base import CommandError
from django.db import transaction
from site_controls.models import SiteDisplay
from .benchmark import BenchmarkRun, snapshot, canonical_hash
from .department_acl import sources_allowed

NAMES = dict(relevance='Answer Relevancy', faith='Faithfulness', precision='Contextual Precision',
             recall='Contextual Recall', hallucination='Hallucination', geval='G-Eval')
COLUMNS = ['deep_model','deep_threshold','deep_status','deep_ms'] + ['deep_'+k for k in NAMES] + ['deep_details']


def request(row, full):
    if row.get('error') or not (row.get('answer') or '').strip() or not (row.get('context') or '').strip():
        return None
    chunks = [s.strip() for s in re.split(r'\n\s*\n(?=\[\d+\]\s)',row['context']) if s.strip()]
    ref = (row.get('evidence') or row.get('terms') or '').strip()
    if ref == '@brak':
        ref = ''
    keys = ['relevance','faith']
    if full:
        keys.append('hallucination')
        if ref:
            keys.extend(['precision','recall','geval'])
    return dict(question=row['q'],answer=row['answer'],chunks=chunks,expected=ref or None,keys=keys)


def display(result):
    items = []
    limit = result['threshold']
    for k,data in result['scores'].items():
        value = data.get('value')
        pct = round(100*value,2) if value is not None else None
        ok = None if pct is None else (pct <= 100-limit if k=='hallucination' else pct >= limit)
        items.append(dict(key=k,name=NAMES[k],pct=pct,ok=ok,parts=data.get('parts',[]),reason=data.get('reason') or data.get('error','')))
    status = 'Błąd pomiaru' if any(i['ok'] is None for i in items) else (
        'OK' if items and all(i['ok'] for i in items) else 'Sprawdź')
    return dict(**result,items_list=items,status=status)


def groups(rows):
    by = {}
    for row in rows:
        result = row.get('deep4195')
        if result:
            key = result['model'],result['threshold'],result['profile']
            by.setdefault(key,[]).append(display(result))
    out = []
    for (model,limit,profile),entries in by.items():
        scores = []
        for k,name in NAMES.items():
            vals = [i['pct'] for e in entries for i in e['items_list'] if i['key']==k and i['pct'] is not None]
            if vals:
                scores.append((name,round(mean(vals),2),len(vals)))
        out.append(dict(model=model,limit=limit,profile=profile,n=len(entries),scores=scores,
                        errors=sum(e['status']=='Błąd pomiaru' for e in entries),
                        passed=sum(e['status']=='OK' for e in entries)))
    return out


def fields(row):
    if not row.get('deep4195'):
        return {}
    d = display(row['deep4195'])
    return dict(deep_model=d['model'],deep_threshold=d['threshold'],deep_status=d['status'],
                deep_ms=d['ms'],deep_details=json.dumps(row['deep4195'],ensure_ascii=False),
                **{'deep_'+i['key']:i['pct'] for i in d['items_list']})


def _stop_worker(proc):
    # EOF lets the interpreter and the Windows venv launcher exit together.
    try:
        with suppress(BrokenPipeError):
            proc.stdin.close()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    finally:
        proc.stdout.close()


@contextmanager
def _workspace():
    folder = tempfile.mkdtemp(prefix='rag-deepeval-')
    try:
        yield folder
    finally:
        for delay in (0, .1, .2, .4, .8, 1.6):
            if delay:
                time.sleep(delay)
            try:
                shutil.rmtree(folder)
                break
            except FileNotFoundError:
                break
            except OSError as exc:
                if not isinstance(exc, PermissionError) and getattr(exc, 'winerror', None) not in (5, 32, 145):
                    raise
        else:
            logging.getLogger(__name__).warning(
                'DeepEval · katalog tymczasowy nadal zajęty. Po zwolnieniu blokady usuń tylko ten katalog: %s', folder)


@contextmanager
def worker(model):
    python = Path(settings.BASE_DIR)/'.venv-deepeval'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():
        raise CommandError('Brak .venv-deepeval. Utwórz środowisko zgodnie z instrukcją instalacji.')
    env = {k:v for k,v in os.environ.items() if k.upper() in
           ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','LANG','LC_ALL','COMSPEC','PATHEXT')}
    with _workspace() as folder:
        env.update(HOME=folder,USERPROFILE=folder,LOCALAPPDATA=folder,APPDATA=folder)
        proc = subprocess.Popen([str(python),'-I','-X','utf8',str(Path(__file__).with_name('deep_worker4195.py').resolve()),model],
            env=env,cwd=folder,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            text=True,encoding='utf-8')
        def read():
            try:
                reply=json.loads(proc.stdout.readline())
            except ValueError:
                raise CommandError('Proces DeepEval zakończony. Sprawdź instalację i pamięć RAM.')
            if 'fatal' in reply:
                raise CommandError('DeepEval · '+reply['fatal']+' · sprawdź ollama list, usługę i instalację 4.3.7.')
            return reply
        def ask(payload):
            proc.stdin.write(json.dumps(payload)+'\n')
            proc.stdin.flush()
            return read()
        try:
            if not read().get('ready'):
                raise CommandError('DeepEval nie jest gotowy.')
            yield ask
        finally:
            _stop_worker(proc)


def run_judge(account,opt,write):
    model = opt['judge']
    if not model or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}',model) or 'cloud' in model.lower():
        raise CommandError('Wskaż lokalny model przez --judge NAZWA z ollama list.')
    limit = opt['limit'] if opt['limit'] is not None else 200
    threshold = opt['threshold'] if opt['threshold'] is not None else 70
    if not 1<=limit<=200 or not 50<=threshold<=100:
        raise CommandError('Limit 1–200, próg 50–100.')
    if any(opt[k] for k in ('openai','retrieval_only','ranx','fail_on_regression')):
        raise CommandError('DeepEval wymaga zapisanej serii z generowaniem.')
    user = account()
    run = BenchmarkRun.objects.filter(owner=user,pk=opt['deepeval'],state='done').first()
    if not run or run.config.get('mode')=='Retrieval':
        raise CommandError('Brak ukończonej serii z generowaniem dla tego użytkownika.')
    def check(row):
        current = account()
        if (current.pk != user.pk or not SiteDisplay.objects.filter(pk=1,quality_lab=True).exists()
            or snapshot(current)[1]!=run.corpus or not sources_allowed(current,row.get('sources',[]))):
            raise CommandError('Zmiana indeksu, uprawnień lub wyłączony panel. Przerwano.')
    selected = set(opt.get('case_no') or [])
    if any(n<1 or n>len(run.rows) for n in selected):
        raise CommandError('Numer próby spoza zakresu serii.')
    if opt.get('retry_errors') and opt['rescore']:
        raise CommandError('Wybierz --retry-errors albo --rescore.')
    todo=[]
    profile='pełny' if opt['full_metrics'] else 'podstawowy'
    for i,row in enumerate(run.rows):
        if selected and i+1 not in selected:
            continue
        data=request(row,opt['full_metrics'])
        if not data:
            continue
        signature=canonical_hash(['4.3.7',model,threshold,data])
        old=row.get('deep4195',{})
        same = old.get('signature') == signature
        if opt.get('retry_errors') and not same:
            continue
        kept = {}
        if same and not opt['rescore']:
            kept = {k:v for k,v in old['scores'].items() if v.get('value') is not None}
        pending = [k for k in data['keys'] if k not in kept]
        if pending:
            todo.append((i,data,signature,kept,pending))
    todo=todo[:limit]
    write(f'Seria #{run.pk} · DeepEval 4.3.7 · {model} · {profile} · do oceny {len(todo)}/{len(run.rows)}')
    if any(r.get('model')==model for r in run.rows):
        write('Uwaga! Sędzia jest tym samym modelem co generator.')
    if not todo:
        write('Brak nowych prób z odpowiedzią i kontekstem. Użyj --rescore, aby powtórzyć ocenę.')
        return
    check(run.rows[todo[0][0]])
    if opt['preview']:
        for i,data,_,_,pending in todo:
            write(f'Próba {i+1} · '+', '.join(NAMES[k] for k in pending))
        return
    errors=0
    with worker(model) as ask:
        for i,data,signature,kept,pending in todo:
            row=run.rows[i]
            check(row)
            write(f'Próba {i+1}/{len(run.rows)} · oceniam…')
            start=time.monotonic()
            received=ask(dict(data,keys=pending))
            scores={k:(kept[k] if k in kept else received.get(k,dict(error='Brak wyniku'))) for k in data['keys']}
            result=dict(at=timezone.now().isoformat(timespec='seconds'),measured=pending,signature=signature,profile=profile,model=model,threshold=threshold,
                        scores=scores,ms=round(1000*(time.monotonic()-start)))
            d=display(result)
            check(row)
            with transaction.atomic():
                locked=BenchmarkRun.objects.select_for_update().get(owner=user,pk=run.pk,state='done')
                target=locked.rows[i]
                if request(target,opt['full_metrics'])!=data or target.get('deep4195')!=row.get('deep4195'):
                    raise CommandError('Inny proces zmienił próbę. Uruchom ponownie.')
                if target.get('deep4195'):
                    target.setdefault('deep_history',[]).append(target['deep4195'])
                target['deep4195']=result
                locked.save(update_fields=['rows'])
            write(d['status']+' · '+' | '.join(x['name']+' '+(str(x['pct'])+'%' if x['pct'] is not None else x['reason']) for x in d['items_list']))
            errors+=int(d['status']=='Błąd pomiaru')
            for item in d['items_list']:
                if item['key'] in kept:
                    write('  '+item['name']+' · zachowano poprzednią ocenę')
                for part in item['parts']:
                    write('  '+item['name']+' · '+('TAK' if part['passed'] else 'NIE')+' · '+part['text'][:250].replace(chr(10),' '))
    if errors:
        raise CommandError('Niepełny pomiar. Wyniki zapisano. Sprawdź szczegóły i ponów z --retry-errors.')

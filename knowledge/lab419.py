from . import __version__
from . import robustness
from . import deep4195 as deep
from .audit41941 import metrics, summary_line
from .retrieval_metrics import EXTRA, extra_fields, comparison
import csv
from .retrieval419 import MODE, report, lines, COLUMNS
from io import BytesIO
from pathlib import Path
from django.http import HttpResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from .benchmark import BenchmarkRun, compare, summary, snapshot
from .error_diagnostics import diagnostics


def lab(request):
    runs = BenchmarkRun.objects.filter(owner=request.user).order_by('-pk')
    pk = request.GET.get('run')
    if pk and (not pk.isascii() or not pk.isdecimal() or len(pk)>16):
        raise Http404
    run = get_object_or_404(runs,pk=int(pk)) if pk else runs.first()
    from .labjobs import control, ACTIVE
    if request.POST.get('action') or request.GET.get('progress')=='1':
        return control(request,runs,run)
    context = {'app_version': __version__, 'web419': bool(run and run.state in ACTIVE), 'history419': runs.defer('rows','cases')[:100]}
    if not run:
        return context
    base = runs.filter(pk=run.baseline,state='done').first()
    if request.method=='POST' and run.state in ('stopped','done'):
        index = request.POST.get('row','')
        verdict = request.POST.get('verdict')
        if not index.isascii() or not index.isdecimal() or len(index)>3 or int(index)>=len(run.rows) or verdict not in ('tak','nie',''):
            raise Http404
        from django.db import transaction
        with transaction.atomic():
            locked = runs.select_for_update().get(pk=run.pk)
            locked.rows[int(index)]['human'] = verdict
            locked.save(update_fields=['rows'])
        return redirect(request.path+'?run='+str(run.pk)+'#case'+index)
    if request.GET.get('export')=='csv':
        return export_csv(run)
    if request.GET.get('export')=='pdf':
        return export_pdf(run)
    try:
        context['index_changed'] = run.corpus != snapshot(request.user)[1]
    except Exception:
        context['index_unknown'] = True
    stats = summary(run)
    if run.cases and run.cases[0].get('variant'):
        paired = run.state=='done' and compare(run,base)
        context['language_groups']=robustness.report(run.rows,base.rows if paired else ())
        context['language_total']=sum(c.get('variant')=='original' for c in run.cases)
    if run.config.get('mode') == MODE:
        diff = compare(run, base) if run.state == 'done' else None
        return dict(context, run419=run, stats419=stats, retrieval419=report(run.rows),
                    diff419=diff, ranking_diff=comparison(run.rows, base.rows) if diff else [])
    for row in run.rows:
        row['diagnostics4192'] = diagnostics(row)
        if row.get('deep4195'):
            row['judge_view'] = deep.display(row['deep4195'])
            row['judge_history'] = [deep.display(h) for h in reversed(row.get('deep_history',[]))]
    diff = compare(run,base) if run.state=='done' else None
    approved = sum(r.get('human')=='tak' for r in run.rows)
    checked = sum(bool(r.get('human')) for r in run.rows)
    keys = [('rate','Zaliczone'),('present','Wzorzec przed skróceniem'),('in_prompt','Frazy po skróceniu'),('coverage','Pokrycie fraz'),('top','Dokument na 1. miejscu'),
            ('hit','Dokument w top 5'),('cite','Numery przypisów')]
    old = summary(base) if diff else {}
    from collections import Counter
    counts = Counter(r['grounding'] for r in run.rows if r.get('grounding'))
    return dict(context,deep_groups=deep.groups(run.rows),audit=metrics(run.rows),ground_counts=list(counts.items()),run419=run,stats419=stats,diff419=diff,old419=old,
                approved419=approved,checked419=checked,
                bars419=[(label,stats[key],old.get(key)) for key,label in keys])


def export_csv(run):
    result = HttpResponse(content_type='text/csv; charset=utf-8')
    result['Content-Disposition'] = f'attachment; filename="rag419-{run.pk}.csv"'
    result.write('\ufeff')
    w = csv.writer(result,delimiter=';')
    fields = 'kind q terms doc evidence ref_chunk ref_file ref_page intent reason present count before prompt_tokens output_tokens tps prompt_ms answer provider model ok hit top cite coverage missing unsupported bad_order numbers negation search generation elapsed error human sources warnings grounding ground_reason confidence original_chars sent_chars in_prompt quote raw_output first_answer raw_status first_ok first_coverage first_cite transition decision grounding_mode fallback quality_ms'.split() + deep.COLUMNS
    retrieval = run.config.get('mode') == MODE
    if retrieval:
        fields = ['q', 'doc', 'ref_chunk', 'elapsed', 'error', 'doc_ids', 'chunk_ids', 'context_ids'] + COLUMNS + EXTRA
    if run.cases and run.cases[0].get('variant'):
        fields += ['family','variant','category','original_q','ok']
        fields = list(dict.fromkeys(fields))
    w.writerow(['seria','wersja']+fields+([] if retrieval else ['diagnostic_codes','diagnostic_details']))
    def safe(value):
        s = '' if value is None else str(value)
        return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s
    for r in run.rows:
        if retrieval:
            r = {**r, **extra_fields(r)}
            w.writerow([run.pk, safe(run.label)] + [safe(r.get(k)) for k in fields])
            continue
        r = {**r, **deep.fields(r)}
        if 'grounding_mode' in r:
            r = dict(r, fallback=r['grounding_mode']=='quote')
        w.writerow([run.pk,safe(run.label)]+[safe(r.get(k)) for k in fields]+[safe(', '.join(d['code'] for d in diagnostics(r))), safe(' | '.join(d['code']+' '+d['label'] for d in diagnostics(r)))])
    return result


def export_pdf(run):
    try:
        import reportlab
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.lib.utils import simpleSplit
    except ImportError:
        return HttpResponse('Zainstaluj reportlab według instrukcji wersji 4.19.',status=503)
    font = next((p for p in (Path('C:/Windows/Fonts/arial.ttf'),
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
        Path(reportlab.__file__).parent/'fonts/Vera.ttf') if p.exists()),None)
    if not font:
        return HttpResponse('Brak czcionki TrueType.',status=503)
    pdfmetrics.registerFont(TTFont('Rag419',str(font)))
    buf = BytesIO()
    c = Canvas(buf,pagesize=(595,842))
    c.setTitle(f'Raport RAG #{run.pk}')
    def page():
        c.setFillColorRGB(.08,.16,.29)
        c.rect(0,770,595,72,fill=1,stroke=0)
        c.setFillColorRGB(1,1,1)
        c.setFont('Rag419',14)
        c.drawString(35,796,f'RAG {run.config.get("version", "?")}   /   Seria #{run.pk}   /   {run.started:%Y-%m-%d}')
        c.setFont('Rag419',9)
        c.drawRightString(560,796,str(c.getPageNumber()))
        return 746
    y = page()
    def line(value,accent=False,color=None):
        nonlocal y
        size = 10 if accent else 9
        import re
        value = re.sub(r'(\S{42})(?=\S)',r'\1 ',str(value))
        for text in simpleSplit(value,'Rag419',size,520):
            if y<40:
                c.showPage()
                y=page()
            c.setFillColorRGB(*(color or ((.05,.36,.43) if accent else (.10,.17,.28))))
            c.setFont('Rag419',size)
            c.drawString(36,y,text)
            y-=14
    s=summary(run)
    line(f"{run.label} / {run.state} / {run.config['mode']} / {s['models']}",True)
    line(f"Próby {s['n']} z {len(run.cases)}   |   Zaliczone {s['passed']}   |   Błędy {s['errors']}")
    if run.config.get('mode') == MODE:
        line(f"Średni czas {s['elapsed']} ms")
        for value in lines(run.rows):
            line(value)
    else:
        line(summary_line(run.rows), True)
        for group in deep.groups(run.rows):
            line(f"DeepEval · {group['model']} · {group['profile']} · próg {group['limit']}% · błędy {group['errors']}",True)
            for name,value,n in group['scores']:
                line(f"{name} {value}% (n={n})")
        line(f"Pokrycie fraz {s['coverage']}%   |   Przypisy {s['cite']}%   |   Średni czas {s['elapsed']} ms")
    for summary_text in robustness.lines(run.rows):
        line(summary_text)
    line('Automatyczne sygnały wymagają weryfikacji merytorycznej.')
    for d in s['diagnostics']:
        line(f"{d['code']} | {d['label']} | {d['count']} | {d['recommendation']}")
    for i,r in enumerate(run.rows,1):
        if y<120:
            c.showPage()
            y=page()
        y-=10
        if r.get('variant'):
            line(f"{r['category']} · pytanie bazowe {r['family']}",True)
            if r['variant']!='original':
                line(r['original_q'])
        line(f"{i}. Zadane Pytanie", True, (.06,.28,.63))
        line(r['q'], True, (.06,.28,.63))
        if run.config.get('mode') != MODE:
            line('Oryginalna odpowiedź LLM', True, (.64,.28,.02))
            line(r.get('raw_output') or ('Pusta odpowiedź' if 'raw_output' in r else r.get('raw_status','Brak zapisu')))
            if r.get('transition'):
                line(r['transition'])
            if r.get('decision') and not r.get('ground_reason'):
                line(r['decision'])
            line(f"Wyszukiwanie {r.get('search','—')} ms | generowanie {r.get('generation','—')} ms | kontrola {r.get('quality_ms','—')} ms")
        line("Ostateczna odpowiedź", True, (.40,.12,.65))
        answer = ("Tryb wyszukiwania bez generowania odpowiedzi." if run.config.get('mode') == MODE
                  else r.get('answer') or "Brak zapisanej odpowiedzi.")
        for part in answer.splitlines():
            line(part, True, (.40,.12,.65))
        if run.config.get('mode') == MODE:
            line(f"Dokument #{r['doc']} | fragment {r.get('ref_chunk')} | czas {r['elapsed']} ms")
            line(r['error'] or f"Pozycje {r['doc_rank']} / {r.get('chunk_rank')} | kontekst {r['context_ids']}")
            continue
        if r.get('deep4195'):
            d=deep.display(r['deep4195'])
            line(f"DeepEval · {d['model']} · {d['status']}", True)
            for item in d['items_list']:
                val = str(item['pct'])+'%' if item['pct'] is not None else 'brak pomiaru'
                line(f"{item['name']} {val} · {item['reason']}")
                for part in item['parts']:
                    line(('TAK' if part['passed'] else 'NIE')+' · '+part['text']+' · '+part['reason'])
        line('Wzorzec: '+r['terms']+'   |   Ocena człowieka: '+(r.get('human') or 'brak'))
        line(f"Test: {'OK' if r['ok'] else 'do oceny'}   |   {r['elapsed']} ms   |   {r['model']}")
        if r.get('grounding'):
            if r.get('ground_reason'):
                line(r['ground_reason'])
            line(f"{r['grounding']} | dopasowanie {r['confidence']}/100 | kontekst {r['sent_chars']} znaków")
        if r.get('reason'):
            line(f"{r['reason']} | Fragmenty {r.get('count','—')} | Tokeny wej./wyj. {r.get('prompt_tokens','—')} / {r.get('output_tokens','—')} | tok/s {r.get('tps','—')}")
        for d in diagnostics(r):
            line(f"{d['code']} | {d['stage']} | {d['label']} | {d['certainty']}")
        if r.get('evidence'):
            line('Cytat wzorcowy: '+r['evidence'])
        if r['error']:
            line('Błąd wykonania · ' + r['error'])
        for src in r.get('sources',[]):
            line(f"[{src['number']}] {src['filename']}   str. {src['page_number'] or '—'}")
    c.save()
    result=HttpResponse(buf.getvalue(),content_type='application/pdf')
    result['Content-Disposition']=f'attachment; filename="rag419-{run.pk}.pdf"'
    return result

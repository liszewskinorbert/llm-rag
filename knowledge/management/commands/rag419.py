from knowledge import __version__
from knowledge.retrieval419 import MODE, eligible, execute_search, lines
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from knowledge.benchmark import (BenchmarkRun, canonical_hash, snapshot, generate, manual,
                                 summary, previous, compare, execute)


class Command(BaseCommand):
    help = f'Testy RAG {__version__}. Domyślnie lokalnie, poza historią pytań.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True)
        parser.add_argument('--limit',type=int,default=None)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--gaps',action='store_true')
        mode.add_argument('--manual',action='store_true')
        mode.add_argument('--repeat',type=int)
        mode.add_argument('--demo',action='store_true')
        mode.add_argument('--score-run', type=int, help='Przelicz zapisaną serię Retrieval bez wywołań modelu.')
        mode.add_argument('--deepeval',type=int,metavar='ID',help='Oceń końcowe odpowiedzi z zapisanej serii.')
        parser.add_argument('--judge',help='Lokalny model Ollama do oceny')
        parser.add_argument('--threshold',type=int,help='Próg DeepEval 50–100, domyślnie 70')
        parser.add_argument('--full-metrics',action='store_true',help='Do sześciu metryk DeepEval')
        parser.add_argument('--retry-errors',action='store_true',help='Ponów tylko brakujące metryki tego samego pomiaru.')
        parser.add_argument('--case-no',type=int,action='append',help='Numer próby DeepEval od 1, można podać wielokrotnie.')
        parser.add_argument('--rescore',action='store_true',help='Ponów także ukończone oceny DeepEval')
        parser.add_argument('--robustness',action='store_true',help='Wygeneruj warianty językowe maksymalnie 20 pytań. Limit dotyczy oryginałów.')
        parser.add_argument('--morfeusz',choices=('on','off'),help='Włącz lub wyłącz lematyzację BM25 dla tej serii.')
        parser.add_argument('--ranx', action='store_true', help='Zweryfikuj ranking w opcjonalnej bibliotece ranx.')
        parser.add_argument('--label',default=__version__)
        parser.add_argument('--preview',action='store_true')
        parser.add_argument('--retrieval-only', action='store_true',
                            help='Tylko lokalne embeddingi i ranking, bez generowania odpowiedzi.')
        parser.add_argument('--openai',action='store_true')
        parser.add_argument('--fail-on-regression',action='store_true')

    def verify_ranking(self, rows):
        from knowledge.ranx_adapter import verify
        try:
            result = verify(rows)
        except ImportError as exc:
            raise CommandError('Sprawdź instalację opcjonalnego ranx (python -m pip install ranx==0.3.21). '+str(exc)) from exc
        except Exception as exc:
            raise CommandError('Weryfikacja ranx nie powiodła się. '+str(exc)) from exc
        if not result:
            raise CommandError('Brak oznaczonych rankingów do oceny.')
        for title, total, used, metrics in result:
            self.stdout.write(f'ranx · {title} · oceniono {used}/{total} · puste rankingi liczone jako zero')
            self.stdout.write(' | '.join(f'{name}={value:.5f}' for name,value in metrics.items()))

    def handle(self,*args,**opt):
        from knowledge.morphology import mode, state
        if opt['robustness'] and (opt['deepeval'] is not None or opt['score_run'] is not None or opt['gaps'] or opt['demo']):
            raise CommandError('Wybierz pytania naturalne, --manual albo --repeat ID.')
        switch = opt['morfeusz']
        if switch and (opt['deepeval'] is not None or opt['score_run'] is not None):
            raise CommandError('Morfeusz wymaga nowego wyszukiwania. Użyj --repeat ID.')
        with mode(switch):
            if switch == 'on' and state()[0] is None:
                raise CommandError('Brak Morfeusza 2. Uruchom python -m pip install -r requirements-morfeusz2.txt')
            return self._run_series(opt)

    def _run_series(self,opt):
        def account():
            user = get_user_model().objects.filter(username=opt['user'],is_active=True,
                                                    is_superuser=True,is_staff=True).first()
            if not user:
                raise CommandError('Wymagany aktywny superadministrator.')
            return user
        if opt['deepeval'] is not None:
            from knowledge.deep4195 import run_judge
            return run_judge(account,opt,self.stdout.write)
        if opt['judge'] or opt['threshold'] is not None or opt['full_metrics'] or opt['rescore'] or opt['retry_errors'] or opt['case_no']:
            raise CommandError('Podaj --deepeval ID.')
        retrieval = opt['retrieval_only']
        if retrieval and opt['openai']:
            raise CommandError('Tryb wyszukiwania wyklucza OpenAI.')
        user = account()
        if opt['score_run'] is not None:
            if any(opt[k] for k in ('openai','preview','fail_on_regression','limit')):
                raise CommandError('Przeliczenie obejmuje całą zapisaną serię bez generowania.')
            run = BenchmarkRun.objects.filter(owner=user, pk=opt['score_run'], state='done', config__mode=MODE).first()
            if not run:
                raise CommandError('Brak ukończonej serii Retrieval tego użytkownika.')
            self.stdout.write(f'Seria #{run.pk} · zapisany ranking TOP 10')
            for line in lines(run.rows):
                self.stdout.write(line)
            if opt['ranx']:
                self.verify_ranking(run.rows)
            return
        if opt['ranx'] and (not retrieval or opt['preview']):
            raise CommandError('Użyj --ranx z --retrieval-only lub --score-run ID bez podglądu.')
        limit = opt['limit'] if opt['limit'] is not None else (200 if opt['demo'] or opt['manual'] or opt['gaps'] else 20)
        if opt['robustness']:
            limit = opt['limit'] if opt['limit'] is not None else 20
            if limit>20:
                raise CommandError('Maksymalnie 20 pytań bazowych.')
        if not 1 <= limit <= 200:
            raise CommandError('Limit 1–200.')
        docs, corpus, config = snapshot(user)
        self.stdout.write('BM25 · '+config['morfeusz2'])
        if not docs.exists():
            raise CommandError('Brak gotowych dokumentów dla bieżącego modelu embeddingów.')
        base = None
        if opt['repeat'] is not None:
            base = BenchmarkRun.objects.filter(owner=user,pk=opt['repeat'],state='done').first()
            if not base or base.corpus != corpus:
                raise CommandError('Brak ukończonej serii lub zmienił się indeks. Utwórz nową serię.')
            if (base.config.get('mode') == MODE) != retrieval:
                raise CommandError('Powtórka wymaga tego samego trybu --retrieval-only co seria bazowa.')
            cases = base.cases
        elif opt['manual']:
            cases = manual(user,limit)
        elif opt['demo']:
            from knowledge.demo419 import demo
            cases = demo(docs)[:limit]
        elif opt['gaps']:
            cases = generate(docs,limit)
        else:
            from knowledge.natural419 import natural
            cases = natural(docs,limit)
        if retrieval:
            usable = [case for case in cases if eligible(case)]
            if len(usable) < len(cases):
                self.stdout.write(f'Pominięto {len(cases)-len(usable)} przypadków bez źródła lub z @brak.')
            cases = usable
        if not cases:
            raise CommandError('Brak przypadków. Dodaj pytania ręczne lub sprawdź dokumenty.')
        allowed = set(docs.values_list('pk',flat=True))
        if any(c['doc'] and c['doc'] not in allowed for c in cases):
            raise CommandError('Oczekiwane źródło nie jest gotowe.')
        if opt['robustness']:
            from knowledge.robustness import expand
            count = min(limit,len(cases))
            try:
                cases = expand(cases[:count])
            except ValueError as exc:
                raise CommandError(str(exc)) from exc
            base = None  # Compare only runs that contain the same variants.
            self.stdout.write(f'Odporność językowa · oryginały {count} · warianty {len(cases)-count}')
        model = config['embedding'] if retrieval else config['model']
        self.stdout.write(f"Liczba pytań: {len(cases)}. Model lokalny: {model}")
        if opt['preview']:
            for i,c in enumerate(cases,1):
                tag = f"[{c['category']} · {c['family']}] " if c.get('variant') else ''
                self.stdout.write(f"{i}. {tag}{c['q']} → {c['terms']} (dok. {c['doc']})")
                if c.get('evidence'):
                    self.stdout.write('   '+c['evidence'])
            return
        if opt['fail_on_regression'] and not base:
            raise CommandError('Wskaż serię odniesienia przez --repeat ID.')
        config.update(version=__version__,mode=MODE if retrieval else 'OpenAI' if opt['openai'] else 'Ollama')
        run = BenchmarkRun.objects.create(owner=user,label=opt['label'][:80],cases=cases,
            suite=canonical_hash([MODE, cases] if retrieval else cases),corpus=corpus,config=config)
        base = base or previous(run)
        run.baseline = base.pk if base else None
        self.stdout.write(f'Seria #{run.pk}')
        try:
            for i,c in enumerate(cases,1):
                if opt['openai']:
                    self.stdout.write(c['q'])
                    if input('Płatne API. Zezwalasz na przesłanie tego pytania i dopuszczonych źródeł do OpenAI wraz z ewentualną korektą? Wpisz TAK: ') != 'TAK':
                        raise CommandError('Brak zgody. Przerwano.')
                user = account()
                _, version, current = snapshot(user)
                if version != corpus or any(config[k]!=v for k,v in current.items()):
                    raise CommandError('Zmiana indeksu lub konfiguracji. Przerwano.')
                row = execute_search(user,c) if retrieval else execute(user,c,opt['openai'])
                run.rows.append(row)
                if i%5==0:
                    run.save(update_fields=['rows','baseline'])
                self.stdout.write(f"{i}/{len(cases)} {row['provider']} {row['elapsed']} ms " +
                                  (row['error'] or ('OK' if row['ok'] else 'do oceny')) +
                                  (' | ' + ', '.join(d['code'] for d in row['diagnostics4192']) if row.get('diagnostics4192') else ''))
                if i>=3 and all(r['error'] for r in run.rows[-3:]):
                    raise CommandError('Trzy kolejne błędy. Sprawdź model, serwer i polityki.')
            if snapshot(account())[1] != corpus:
                raise CommandError('Indeks zmieniony podczas testu.')
            run.state = 'done'
        finally:
            if run.state != 'done':
                run.state = 'stopped'
            run.save(update_fields=['rows','state','baseline'])
        stats = summary(run)
        self.stdout.write(f"Seria #{run.pk}, zaliczone {stats['passed']}/{len(cases)}, błędy {stats['errors']}.")
        if retrieval:
            self.stdout.write(f"Średni czas {stats['elapsed']} ms")
            for line in lines(run.rows):
                self.stdout.write(line)
            if opt['ranx']:
                self.verify_ranking(run.rows)
        else:
            from knowledge.audit41941 import summary_line
            self.stdout.write(summary_line(run.rows))
        diff = compare(run,base)
        if cases[0].get('variant'):
            from knowledge.robustness import lines as language_lines
            for line in language_lines(run.rows,base.rows if diff else ()):
                self.stdout.write(line)
        if diff and retrieval:
            from knowledge.retrieval_metrics import comparison
            for group in comparison(run.rows, base.rows):
                self.stdout.write(f"{group['title']} · wspólne próby {group['n']} · " +
                    ' | '.join(f'{m} {delta:+.5f}' for m, _, _, delta in group['changes']))
        if diff:
            self.stdout.write(f"Porównanie z #{base.pk}. Regresje {diff['lost']}, poprawy {diff['gained']}")
            if opt['fail_on_regression'] and (diff['lost'] or stats['errors']):
                raise CommandError('Regresja lub błąd serii.')

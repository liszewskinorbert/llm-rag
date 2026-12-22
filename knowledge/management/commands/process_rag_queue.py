# cpu_rag department ACL v1
"""Indeksowanie dokumentów z konsoli lub z przycisku w przeglądarce.

CLI bez --owner zachowuje dotychczasowe działanie. Tryb z job-id
obsługuje dokumenty dostępne do indeksowania dla właściciela zadania.
"""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from knowledge.models import Document, IndexingJob
from knowledge.rag import index_document


class Command(BaseCommand):
    help = 'Indeksuje dokumenty pending (--limit 1..100).'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=10)
        parser.add_argument('--reindex-old', action='store_true', help='Dodaj do kolejki stare dokumenty')
        parser.add_argument('--reindex-all', action='store_true', help='Ponownie indeksuj wszystkie dokumenty gotowe')
        parser.add_argument('--owner', type=int, default=None, help='Ogranicz do dokumentów tego użytkownika')
        parser.add_argument('--job-id', type=int, default=None, help='Zadanie uruchomione z panelu')

        parser.add_argument('--upgrade', action='store_true', help='Dodaj wektory do gotowego dokumentu')
        parser.add_argument('--document-id', type=int, default=None, help='Tylko wskazany dokument z zadania')

    def handle(self, *args, **options):
        limit = options['limit']
        if not 1 <= limit <= 100:
            raise CommandError('Limit musi być w zakresie 1..100.')
        owner_id = options['owner']
        job_id = options['job_id']
        document_id = options.get('document_id')
        upgrade = options['upgrade']
        if upgrade and document_id is None:
            raise CommandError('--upgrade wymaga wskazania jednego dokumentu.')
        if job_id is not None and (options['reindex_all'] or options['reindex_old']):
            raise CommandError('Zadanie z przeglądarki nie może zmieniać zakresu indeksowania.')
        if document_id is not None and (owner_id is None or job_id is None
                or options.get('reindex_all') or options.get('reindex_old')):
            raise CommandError('--document-id wymaga zadania właściciela i nie łączy się z reindeksowaniem.')
        job = None
        if job_id is not None:
            if owner_id is None:
                raise CommandError('--job-id wymaga --owner.')
            # Atomowe przejęcie zadania, także przy powielonym starcie subprocess.
            changed = IndexingJob.objects.filter(
                pk=job_id, owner_id=owner_id, status='queued'
            ).update(status='running', started_at=timezone.now())
            if not changed:
                raise CommandError('Zadanie nie istnieje, ma innego właściciela lub już wystartowało.')
            job = IndexingJob.objects.get(pk=job_id)
            limit = job.limit

        try:
            from knowledge.department_acl import scope_token
            from knowledge.indexing_queue import eligible_documents
            scope = Document.objects.filter(department__isnull=False)
            if owner_id is not None:
                from django.contrib.auth import get_user_model
                account = get_user_model().objects.filter(pk=owner_id, is_active=True).first()
                if account is None:
                    raise CommandError('Brak aktywnego właściciela.')
                if job is not None and job.acl_scope != scope_token(account):
                    raise CommandError('Zmieniły się uprawnienia właściciela zadania.')
                scope = eligible_documents(account)
                # Explicit CLI --owner without a web job keeps its owner-only meaning.
                if job is None:
                    scope = scope.filter(owner_id=owner_id)
            if job and job.document_ids:
                scope = scope.filter(pk__in=job.document_ids)
            if document_id is not None:
                scope = scope.filter(pk=document_id)
            if options['reindex_all']:
                count = scope.filter(status='ready').update(status='pending')
                self.stdout.write(f'Do ponownego indeksowania wszystkich dokumentów: {count}')
            if options['reindex_old']:
                from knowledge.ingestion import PARSER_VERSION
                count = scope.filter(status='ready', parser_version__lt=PARSER_VERSION).update(status='pending')
                self.stdout.write(f'Do ponownego indeksowania: {count}')
            # Tylko wybrana partia może zmienić status. Zachowaj błąd poza limitem.
            states = ('pending', 'failed') if job is not None and job.retry_failed else ('pending',)
            if upgrade:
                states = ('ready',)
            batch = list(scope.filter(status__in=states).order_by('pk').values_list('pk', 'status')[:limit])
            if job is not None:
                IndexingJob.objects.filter(pk=job.pk).update(total=len(batch))
            successes, failures, errors = 0, 0, []
            for pk, previous_status in batch:
                if job is not None:
                    fresh_account = get_user_model().objects.filter(pk=owner_id, is_active=True).first()
                    if (fresh_account is None or scope_token(fresh_account) != job.acl_scope
                            or fresh_account.is_superuser != account.is_superuser):
                        raise CommandError('Zmieniły się uprawnienia właściciela zadania.')
                # Zabezpieczenie przed przetworzeniem tego samego dokumentu
                # przez dwa równoczesne procesy.
                candidate = scope.filter(pk=pk, status=previous_status)
                claimed = candidate.exists() if upgrade else candidate.update(status='processing', error='')
                if not claimed:
                    if job is not None:
                        from django.db.models import F
                        IndexingJob.objects.filter(pk=job.pk).update(total=F('total')-1)
                    continue
                doc = Document.objects.get(pk=pk)
                try:
                    if upgrade:
                        index_document(doc, upgrade=True)
                    else:
                        index_document(doc)
                    doc.refresh_from_db()
                    if doc.status != 'ready':
                        raise RuntimeError('Indeksator nie zakończył dokumentu w stanie ready.')
                    successes += 1
                    self.stdout.write(self.style.SUCCESS(f'OK {pk}: {doc.filename} ({doc.chunk_count} fragmentów)'))
                except Exception as exc:
                    # Do not overwrite a KQG rejection (review) or an already recorded failure.
                    if not upgrade:
                        Document.objects.filter(pk=pk, status='processing').update(status='failed', error='Indeksowanie nie powiodło się.')
                    failures += 1
                    errors.append(f'{doc.filename}: {str(exc)[:300]}')
                    self.stderr.write(f'BŁĄD {pk}: {exc}')
                if job is not None:
                    IndexingJob.objects.filter(pk=job.pk).update(
                        succeeded=successes, failed_count=failures,
                        output='\n'.join(errors)[:4000]
                    )
            if job is not None:
                IndexingJob.objects.filter(pk=job.pk).update(
                    status='completed' if failures == 0 else 'failed',
                    finished_at=timezone.now(),
                    output=('\n'.join(errors) if errors else f'Przetworzono {successes} dokumentów.')[:4000],
                )
        except Exception as exc:
            if job is not None:
                IndexingJob.objects.filter(pk=job.pk).update(
                    status='failed', finished_at=timezone.now(), output=str(exc)[:4000]
                )
            raise

"""Indeksowanie dokumentów z konsoli lub z przycisku w przeglądarce.

CLI bez --owner zachowuje dotychczasowe działanie. Tryb z job-id
obsługuje wyłącznie dokumenty właściciela zadania.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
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

    def handle(self, *args, **options):
        limit = options['limit']
        if not 1 <= limit <= 100:
            raise CommandError('Limit musi być w zakresie 1..100.')
        owner_id = options['owner']
        job_id = options['job_id']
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
            scope = Document.objects.all()
            if owner_id is not None:
                scope = scope.filter(owner_id=owner_id)
            if options['reindex_all']:
                count = scope.filter(status='ready').update(status='pending')
                self.stdout.write(f'Do ponownego indeksowania wszystkich dokumentów: {count}')
            if options['reindex_old']:
                from knowledge.ingestion import PARSER_VERSION
                count = scope.filter(status='ready', parser_version__lt=PARSER_VERSION).update(status='pending')
                self.stdout.write(f'Do ponownego indeksowania: {count}')
            if job is not None and job.retry_failed:
                # Ponowienie odbywa się WYŁĄCZNIE po świadomym zaznaczeniu checkboxa.
                count = scope.filter(status='failed').update(status='pending', error='')
                self.stdout.write(f'Ponowiono błędne dokumenty: {count}')

            pks = list(scope.filter(status='pending').order_by('pk').values_list('pk', flat=True)[:limit])
            if job is not None:
                IndexingJob.objects.filter(pk=job.pk).update(total=len(pks))
            successes, failures, errors = 0, 0, []
            for pk in pks:
                # Zabezpieczenie przed przetworzeniem tego samego dokumentu
                # przez dwa równoczesne procesy.
                if not Document.objects.filter(pk=pk, status='pending').update(status='processing'):
                    continue
                doc = Document.objects.get(pk=pk)
                try:
                    index_document(doc)
                    successes += 1
                    self.stdout.write(self.style.SUCCESS(f'OK {pk}: {doc.filename} ({doc.chunk_count} fragmentów)'))
                except Exception as exc:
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

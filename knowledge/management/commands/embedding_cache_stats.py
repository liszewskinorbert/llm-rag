from datetime import timedelta
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from ...models import EmbeddingCacheEntry


class Command(BaseCommand):
    help = 'Statystyki cache; opcjonalne usunięcie starych lub wszystkich wpisów (nie usuwa indeksu RAG).'

    def add_arguments(self, parser):
        parser.add_argument('--purge-days', type=int)
        parser.add_argument('--clear', action='store_true')
        parser.add_argument('--confirm', action='store_true')

    def handle(self, *args, **options):
        qs = EmbeddingCacheEntry.objects.all()
        days = options['purge_days']
        if options['clear'] and days is not None:
            raise CommandError('Wybierz jedną operację usuwania.')
        if days is not None and days < 1:
            raise CommandError('Liczba dni musi wynosić co najmniej 1.')
        if options['clear'] or days is not None:
            if not options['confirm']:
                raise CommandError('Wymagane --confirm.')
            if days is not None:
                qs = qs.filter(created_at__lt=timezone.now()-timedelta(days=days))
            count, _ = qs.delete()
            self.stdout.write(f'Usunięto wpisów cache: {count}')
        self.stdout.write(f'Wpisy cache: {EmbeddingCacheEntry.objects.count()}')
        self.stdout.write(f'Konfiguracje: {EmbeddingCacheEntry.objects.values("signature").distinct().count()}')

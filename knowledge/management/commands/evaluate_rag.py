"""Uruchom testy jakości w workerze: python manage.py evaluate_rag --user norbi"""
import uuid
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from knowledge.models import EvaluationCase
from knowledge.evaluation import evaluate_case

class Command(BaseCommand):
    help = 'Wykonuje testy RAG danego użytkownika. Nie uruchamia się w żądaniu WWW.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True)
        parser.add_argument('--limit', type=int, default=20)

    def handle(self, *args, **options):
        if not (1 <= options['limit'] <= 100):
            raise CommandError('Limit musi być w zakresie 1..100')
        owner = get_user_model().objects.filter(username=options['user']).first()
        if not owner:
            raise CommandError('Nie znaleziono użytkownika')
        run = uuid.uuid4()
        cases = EvaluationCase.objects.filter(owner=owner, enabled=True).order_by('pk')[:options['limit']]
        count=0
        for case in cases:
            row=evaluate_case(case, run_id=run)
            count += 1
            self.stdout.write(f'{case.pk}: slowa={row.terms_passed}, zrodlo={row.source_passed}, czas={row.elapsed_ms}ms, blad={bool(row.error)}')
        self.stdout.write(self.style.SUCCESS(f'Uruchomienie {run}: {count} testów'))

from django.core.management.base import BaseCommand, CommandError
from knowledge.morphology import state
from knowledge.ranking import tokenize


class Command(BaseCommand):
    help = 'Sprawdź lokalny słownik i lematy używane przez BM25 bez połączenia z Ollamą.'

    def add_arguments(self, parser):
        parser.add_argument('text', nargs='*')

    def handle(self, *args, **options):
        transform, label = state()
        self.stdout.write(label)
        if transform is None:
            raise CommandError('Sprawdź RAG_MORFEUSZ2 i instalację w głównym środowisku Django.')
        text = ' '.join(options['text']) or 'drukarkami haseł urządzeń użytkownikowi P1 HD-07 MFA VPN'
        for token in tokenize(text):
            self.stdout.write(f'{token} → {transform(token) or token}')

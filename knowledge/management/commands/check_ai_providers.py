from django.core.management.base import BaseCommand, CommandError
from knowledge.ai_providers import (llm_identifier, embedding_identifier,
                                     answer, embeddings)

class Command(BaseCommand):
    help = 'Pokazuje konfigurację AI; opcjonalne próby połączenia mogą naliczać koszty API.'

    def add_arguments(self, parser):
        parser.add_argument('--chat', action='store_true', help='Wyślij pytanie testowe do LLM (koszt API).')
        parser.add_argument('--embed', action='store_true', help='Wygeneruj embedding testowy (koszt API).')

    def handle(self, *args, **opts):
        self.stdout.write(f'LLM: {llm_identifier()}')
        self.stdout.write(f'EMBED: {embedding_identifier()}')
        try:
            if opts['embed']:
                vec = embeddings(['Próba połączenia RAG.'])[0]
                self.stdout.write(f'Embedding OK: {len(vec)} wymiarów')
            if opts['chat']:
                self.stdout.write(answer('Co to za dokument?', '[1] test.txt: To test połączenia.'))
        except Exception as exc:
            raise CommandError(str(exc)) from exc

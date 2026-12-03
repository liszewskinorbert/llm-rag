from django.core.management.base import BaseCommand
from knowledge.models import FolderSource
from knowledge.sync import sync_folder


class Command(BaseCommand):
    help = 'Synchronizacja zdefiniowanych katalogów RAG (uruchamiaj przez Harmonogram zadań)'

    def add_arguments(self, parser):
        parser.add_argument('--folder-id', type=int, default=None)

    def handle(self, *args, **options):
        folders = FolderSource.objects.filter(enabled=True)
        if options['folder_id'] is not None:
            folders = folders.filter(pk=options['folder_id'])
        for folder in folders:
            try:
                result = sync_folder(folder, defer_index=True)
                self.stdout.write(f'{folder.pk} {folder.relative_path}: {result}')
            except Exception as exc:
                folder.last_error = str(exc)[:2000]
                folder.save(update_fields=['last_error'])
                self.stderr.write(f'{folder.pk}: {exc}')

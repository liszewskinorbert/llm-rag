from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from knowledge.department_acl import DEPARTMENTS, department_root
from django.contrib.auth.models import Group


class Command(BaseCommand):
    help = "Tworzy puste katalogi działów w RAG_SYNC_ROOT. Nie kopiuje dokumentów ani nie nadaje uprawnień systemowych."

    def handle(self, *args, **options):
        if not settings.RAG_SYNC_ROOT:
            raise CommandError("Najpierw ustaw RAG_SYNC_ROOT wskazujący prywatny katalog poza katalogiem publicznym i MEDIA_ROOT.")
        root = Path(settings.RAG_SYNC_ROOT).expanduser()
        if not root.is_absolute():
            raise CommandError("Podaj absolutną ścieżkę do RAG_SYNC_ROOT.")
        root.mkdir(parents=True, exist_ok=True)
        for name, folder in DEPARTMENTS.items():
            group = Group.objects.get(name=name)
            (root / folder).mkdir(exist_ok=True, mode=0o700)
            try:
                local = department_root(group)
            except ValueError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(f"{name}: {local}")
        self.stdout.write("Przypisz konta do grup w Django Admin. ACL systemu operacyjnego ustaw oddzielnie, jeśli katalogi są udostępniane poza aplikacją.")

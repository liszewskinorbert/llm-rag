"""Explicit admin/CLI migration of one document without deleting its original."""
from pathlib import Path
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from knowledge.department_acl import DEPARTMENTS, grouped_upload_to
from knowledge.models import Document, IndexingJob


class Command(BaseCommand):
    help = "Przypisuje wskazany dokument do działu i kopiuje go do prywatnego katalogu działu. Domyślnie tylko podgląd."

    def add_arguments(self, parser):
        parser.add_argument("document_id", type=int)
        parser.add_argument("--department", choices=tuple(DEPARTMENTS), required=True)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        with transaction.atomic():
            group = Group.objects.filter(name=options["department"]).first()
            doc = Document.objects.select_for_update().filter(pk=options["document_id"]).first()
            if not group or not doc or not doc.file:
                raise CommandError("Nie znaleziono działu, dokumentu lub pliku.")
            if doc.source_folder_id and doc.source_folder.department_id != group.pk:
                raise CommandError("Najpierw odłącz albo popraw źródło folderu; nie przeniesiono dokumentu.")
            if doc.status == "processing" or IndexingJob.objects.filter(owner=doc.owner, status__in=["queued","running"]).exists():
                raise CommandError("Poczekaj na zakończenie indeksowania.")
            old_file = doc.file.name
            self.stdout.write(f"Dokument {doc.pk}: {doc.filename}. Docelowy dział: {group.name}.")
            if not options["apply"]:
                self.stdout.write("Tylko podgląd. Aby wykonać kopię i przypisać dział, dodaj --apply.")
                return
            if doc.department_id == group.pk and old_file.startswith(f"documents/groups/{group.pk}/"):
                self.stdout.write("Dokument jest już w katalogu działu.")
                return
            doc.department = group
            storage = doc.file.storage
            try:
                with storage.open(old_file, "rb") as input_file:
                    dest = storage.save(grouped_upload_to(doc, Path(old_file).name), input_file)
            except OSError as exc:
                raise CommandError(f"Nie udało się skopiować pliku. Zapis bazy niezmieniony: {exc}") from exc
            doc.file.name = dest
            doc.save(update_fields=["department", "file"])
            self.stdout.write("Przypisano dział i skopiowano plik. Poprzednią kopię zachowano; stary adres nie jest udostępniany przez aplikację.")

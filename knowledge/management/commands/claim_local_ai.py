"""Jednorazowe i jawne przypisanie chronionej konfiguracji lokalnej administratorowi."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from knowledge.models import AIConfiguration

class Command(BaseCommand):
    help = 'Nadaj właściciela konfiguracji lokalnej: --username LOGIN. Tylko lokalnie, z dostępem do serwera.'
    def add_arguments(self, parser):
        parser.add_argument('--username', required=True)
    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options['username'], is_active=True, is_staff=True).first()
        if user is None:
            raise CommandError('Nie znaleziono aktywnego administratora o wskazanym loginie.')
        with transaction.atomic():
            cfg, _ = AIConfiguration.objects.select_for_update().get_or_create(pk=1)
            if cfg.owner_id is not None and cfg.owner_id != user.pk:
                raise CommandError('Właściciel już istnieje. Nie zmieniaj go bez formalnej procedury przekazania.')
            cfg.owner = user
            cfg.save(update_fields=['owner'])
        self.stdout.write(self.style.SUCCESS('Właścicielem lokalnej Ollama jest: '+str(user.username)))

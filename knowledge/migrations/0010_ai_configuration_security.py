from django.db import migrations, models
from django.db.models import Q


def verify_singleton(apps, schema_editor):
    Config = apps.get_model('knowledge', 'AIConfiguration')
    if Config.objects.exclude(pk=1).exists():
        raise RuntimeError('W bazie są dodatkowe konfiguracje AI. Zrób kopię i wyjaśnij rekordy przed migracją 0010.')


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0009_indexingjob')]
    operations = [
        migrations.AddField(model_name='aiconfiguration', name='name', field=models.CharField(default='Konfiguracja główna', max_length=120, help_text='Nazwa widoczna w panelu administracyjnym.')),
        migrations.AddField(model_name='aiconfiguration', name='is_active', field=models.BooleanField(default=True, verbose_name='Aktywna', help_text='Nieaktywna konfiguracja wyłącza wywołania LLM i embeddingów; nie przełącza na inne modele.')),
        migrations.AddField(model_name='aiconfiguration', name='is_locked', field=models.BooleanField(default=True, verbose_name='Zablokowana', help_text='Blokuje edycję do czasu odblokowania hasłem konfiguracji.')),
        migrations.AddField(model_name='aiconfiguration', name='change_password_hash', field=models.CharField(max_length=256, blank=True, editable=False, help_text='Hash hasła do ochrony zmian konfiguracji.')),
        migrations.RunPython(verify_singleton, migrations.RunPython.noop),
        migrations.AddConstraint(model_name='aiconfiguration', constraint=models.CheckConstraint(condition=Q(pk=1), name='ai_configuration_singleton_pk1')),
    ]

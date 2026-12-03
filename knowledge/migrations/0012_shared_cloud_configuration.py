from django.db import migrations, models


def migrate_one_legacy_profile(apps, schema_editor):
    """Kopiuj tylko jednoznaczny profil; nie nadpisuj danych ani nie usuwaj profili."""
    Legacy = apps.get_model('knowledge', 'CloudAIProfile')
    Shared = apps.get_model('knowledge', 'SharedCloudAIConfiguration')
    existing = list(Legacy.objects.all().order_by('pk')[:2])
    if len(existing) != 1:
        # 0 lub wiele: decyzja administratora wymagana; profile zachowane.
        return
    profile = existing[0]
    keys = ('name', 'is_active', 'llm_provider', 'embedding_provider',
            'openai_chat_model', 'openai_embed_model', 'compatible_api_base_url',
            'compatible_chat_model', 'compatible_embed_model', 'openai_key_ciphertext',
            'compatible_key_ciphertext', 'cloud_max_output_tokens', 'openai_extra',
            'compatible_extra', 'embedding_api_extra', 'revision')
    Shared.objects.update_or_create(pk=1, defaults={key: getattr(profile, key) for key in keys})


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0011_admin_cloud_profiles')]
    operations = [
        migrations.AddField(
            model_name='aiconfiguration', name='owner_uses_local',
            field=models.BooleanField(default=True, help_text='Jeśli wyłączone, właściciel korzysta ze wspólnej konfiguracji chmurowej; dostęp do ustawień lokalnych nadal wymaga hasła.'),
        ),
        migrations.CreateModel(
            name='SharedCloudAIConfiguration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(default='Wspólna konfiguracja chmurowa', max_length=120)),
                ('is_active', models.BooleanField(default=True, verbose_name='Aktywna')),
                ('llm_provider', models.CharField(choices=[('openai', 'OpenAI'), ('openai_compatible', 'Zgodne API')], default='openai', max_length=30)),
                ('embedding_provider', models.CharField(choices=[('openai', 'OpenAI'), ('openai_compatible', 'Zgodne API')], default='openai', max_length=30)),
                ('openai_chat_model', models.CharField(default='gpt-4.1-mini', help_text='Model odpowiedzi w API OpenAI.', max_length=150)),
                ('openai_embed_model', models.CharField(default='text-embedding-3-small', help_text='Model wektorowy OpenAI; zmiana wymaga ponownego indeksowania dokumentów.', max_length=150)),
                ('compatible_api_base_url', models.URLField(blank=True, help_text='Publiczny adres HTTPS do /v1.')),
                ('compatible_chat_model', models.CharField(blank=True, max_length=150)),
                ('compatible_embed_model', models.CharField(blank=True, max_length=150)),
                ('openai_key_ciphertext', models.TextField(blank=True, editable=False)),
                ('compatible_key_ciphertext', models.TextField(blank=True, editable=False)),
                ('cloud_max_output_tokens', models.PositiveIntegerField(default=400, help_text='Maksymalna liczba tokenów odpowiedzi z API.')),
                ('openai_extra', models.JSONField(blank=True, default=dict, help_text='Dodatkowe parametry OpenAI Responses (JSON).')),
                ('compatible_extra', models.JSONField(blank=True, default=dict, help_text='Dodatkowe parametry Chat Completions (JSON).')),
                ('embedding_api_extra', models.JSONField(blank=True, default=dict, help_text='Dodatkowe parametry embeddingów (JSON).')),
                ('revision', models.PositiveIntegerField(default=1, editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Wspólna konfiguracja chmurowa',
                'verbose_name_plural': 'Wspólna konfiguracja chmurowa',
                'constraints': [models.CheckConstraint(condition=models.Q(pk=1), name='shared_cloud_ai_singleton_pk1')],
            },
        ),
        migrations.RunPython(migrate_one_legacy_profile, migrations.RunPython.noop),
    ]

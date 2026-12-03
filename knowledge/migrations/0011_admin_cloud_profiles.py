from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [
        ('knowledge', '0010_ai_configuration_security'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name='aiconfiguration', name='owner',
            field=models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='protected_local_ai_configurations', null=True, blank=True,
                                    help_text='Właściciel chronionej konfiguracji lokalnej. Nadaj poleceniem claim_local_ai.'),
        ),
        migrations.AlterModelOptions(name='aiconfiguration', options={
            'verbose_name':'Chroniona konfiguracja lokalnej Ollama',
            'verbose_name_plural':'Chroniona konfiguracja lokalnej Ollama'}),
        migrations.CreateModel(name='CloudAIProfile', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('name', models.CharField(max_length=120, default='Moje modele chmurowe')),
            ('is_active', models.BooleanField(default=True, verbose_name='Aktywna')),
            ('mode', models.CharField(max_length=10, default='cloud', choices=[('cloud','Chmura API'),('local','Lokalna Ollama (tylko właściciel)')])),
            ('llm_provider', models.CharField(max_length=30, default='openai', choices=[('openai','OpenAI'),('openai_compatible','Zgodne API')])),
            ('embedding_provider', models.CharField(max_length=30, default='openai', choices=[('openai','OpenAI'),('openai_compatible','Zgodne API')])),
            ('openai_chat_model', models.CharField(max_length=150, default='gpt-4.1-mini', help_text='Model odpowiedzi w API OpenAI.')),
            ('openai_embed_model', models.CharField(max_length=150, default='text-embedding-3-small', help_text='Model wektorowy OpenAI; zmiana wymaga ponownego indeksowania dokumentów.')),
            ('compatible_api_base_url', models.URLField(blank=True, help_text='Publiczny adres HTTPS do /v1.')),
            ('compatible_chat_model', models.CharField(max_length=150, blank=True)),
            ('compatible_embed_model', models.CharField(max_length=150, blank=True)),
            ('openai_key_ciphertext', models.TextField(blank=True, editable=False)),
            ('compatible_key_ciphertext', models.TextField(blank=True, editable=False)),
            ('cloud_max_output_tokens', models.PositiveIntegerField(default=400, help_text='Maksymalna liczba tokenów odpowiedzi z API.')),
            ('openai_extra', models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry OpenAI Responses (JSON).')),
            ('compatible_extra', models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry Chat Completions (JSON).')),
            ('embedding_api_extra', models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry embeddingów (JSON).')),
            ('revision', models.PositiveIntegerField(default=1, editable=False)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('owner', models.OneToOneField(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.CASCADE, related_name='cloud_ai_profile')),
        ], options={'verbose_name':'Moja konfiguracja chmurowa','verbose_name_plural':'Moje konfiguracje chmurowe'}),
    ]

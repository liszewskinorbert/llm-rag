from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('knowledge', '0006_evaluation')]
    operations = [
        migrations.CreateModel(name='AIConfiguration', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('llm_provider', models.CharField(choices=[('ollama','Ollama lokalnie'),('openai','OpenAI API'),('openai_compatible','API zgodne z OpenAI')], default='ollama', max_length=30)),
            ('embedding_provider', models.CharField(choices=[('ollama','Ollama lokalnie'),('openai','OpenAI API')],default='ollama',max_length=30)),
            ('ollama_url', models.URLField(default='http://127.0.0.1:11434')),
            ('ollama_chat_model', models.CharField(default='qwen2.5:1.5b',max_length=150)),
            ('ollama_embed_model', models.CharField(default='qwen3-embedding:0.6b',max_length=150)),
            ('openai_chat_model', models.CharField(default='gpt-4.1-mini',max_length=150)),
            ('openai_embed_model', models.CharField(default='text-embedding-3-small',max_length=150)),
            ('compatible_api_base_url', models.URLField(blank=True,help_text='Zaufany publiczny adres HTTPS kończący się na /v1')),
            ('compatible_chat_model',models.CharField(blank=True,max_length=150)),
            ('openai_key_ciphertext',models.TextField(blank=True,editable=False)),
            ('compatible_key_ciphertext',models.TextField(blank=True,editable=False)),
            ('revision',models.PositiveIntegerField(default=1,editable=False)),
            ('updated_at',models.DateTimeField(auto_now=True)),
        ],options={'verbose_name':'Konfiguracja AI','verbose_name_plural':'Konfiguracja AI'}),
    ]

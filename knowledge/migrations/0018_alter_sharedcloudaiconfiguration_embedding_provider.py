from django.db import migrations, models


def normalize_provider(apps, schema_editor):
    config = apps.get_model('knowledge', 'SharedCloudAIConfiguration')
    config.objects.using(schema_editor.connection.alias).filter(embedding_provider='ollama_local').update(embedding_provider='ollama')


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0017_knowledge_review')]
    operations = [
        migrations.AlterField(
            model_name='sharedcloudaiconfiguration',
            name='embedding_provider',
            field=models.CharField(choices=[('openai', 'OpenAI'), ('openai_compatible', 'Zgodne API'), ('ollama', 'Ollama lokalnie (istniejące embeddingi)')], default='openai', max_length=30),
        ),
        migrations.RunPython(normalize_provider, migrations.RunPython.noop),
    ]

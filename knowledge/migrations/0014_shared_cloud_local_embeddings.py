from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0013_polish_admin_labels')]
    operations = [
        migrations.AlterField(
            model_name='sharedcloudaiconfiguration',
            name='embedding_provider',
            field=models.CharField(
                max_length=30,
                default='openai',
                choices=[('openai', 'OpenAI'),
                         ('openai_compatible', 'Zgodne API'),
                         ('ollama', 'Ollama lokalnie (istniejące embeddingi)')],
            ),
        ),
    ]

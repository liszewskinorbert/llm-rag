from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0020_indexing_queue_configuration')]
    operations = [migrations.CreateModel(
        name='EmbeddingCacheEntry',
        fields=[
            ('key', models.CharField(max_length=64, primary_key=True, serialize=False)),
            ('scope', models.CharField(max_length=64, db_index=True)),
            ('signature', models.CharField(max_length=64, db_index=True)),
            ('vector', models.JSONField()),
            ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
        ],
        options={'verbose_name': 'Wektor cache embeddingów', 'verbose_name_plural': 'Wektory cache embeddingów'},
    )]

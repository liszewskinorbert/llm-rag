from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0002_chunk_page_number')]

    operations = [
        migrations.CreateModel(name='FolderSource', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('relative_path', models.CharField(max_length=300)),
            ('recursive', models.BooleanField(default=True)),
            ('enabled', models.BooleanField(default=True)),
            ('last_sync', models.DateTimeField(null=True, blank=True)),
            ('last_error', models.TextField(blank=True)),
            ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rag_folders', to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.AddConstraint(model_name='foldersource', constraint=models.UniqueConstraint(fields=('owner','relative_path'), name='unique_owner_folder')),
        migrations.AddField(model_name='document', name='index_revision', field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='document', name='source_folder', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='documents', to='knowledge.foldersource')),
        migrations.AddField(model_name='document', name='source_relative_path', field=models.CharField(blank=True, max_length=1024)),
        migrations.AddField(model_name='document', name='source_sha256', field=models.CharField(blank=True, max_length=64)),
        migrations.CreateModel(name='AnswerCache', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('cache_key', models.CharField(max_length=64)),
            ('answer', models.TextField()),
            ('sources', models.JSONField(default=list)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rag_cache', to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.AddConstraint(model_name='answercache', constraint=models.UniqueConstraint(fields=('owner','cache_key'), name='unique_user_cache_key')),
        migrations.CreateModel(name='QueryLog', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('question', models.TextField()), ('answer', models.TextField(blank=True)),
            ('sources', models.JSONField(default=list)), ('model_name', models.CharField(max_length=150)),
            ('searched_chunks', models.PositiveIntegerField(default=0)),
            ('selected_chunks', models.PositiveIntegerField(default=0)),
            ('search_ms', models.PositiveIntegerField(default=0)),
            ('generation_ms', models.PositiveIntegerField(default=0)),
            ('total_ms', models.PositiveIntegerField(default=0)),
            ('cache_hit', models.BooleanField(default=False)),
            ('feedback', models.CharField(blank=True, choices=[('good', 'Poprawna'), ('bad', 'Niepoprawna')], max_length=12)),
            ('feedback_note', models.CharField(blank=True, max_length=500)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rag_queries', to=settings.AUTH_USER_MODEL)),
        ], options={'ordering':['-created_at']}),
    ]

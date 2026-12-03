from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name='Document', fields=[('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')), ('file', models.FileField(upload_to='documents/%Y/%m/%d')), ('filename', models.CharField(max_length=255)), ('uploaded_at', models.DateTimeField(auto_now_add=True)), ('embedding_model', models.CharField(blank=True, max_length=150)), ('chunk_count', models.PositiveIntegerField(default=0)), ('status', models.CharField(default='pending', max_length=20)), ('error', models.TextField(blank=True)), ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rag_documents', to=settings.AUTH_USER_MODEL))]),
        migrations.CreateModel(name='Chunk', fields=[('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')), ('position', models.PositiveIntegerField()), ('text', models.TextField()), ('vector', models.JSONField()), ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='chunks', to='knowledge.document'))]),
        migrations.AddConstraint(model_name='chunk', constraint=models.UniqueConstraint(fields=('document', 'position'), name='unique_doc_chunk'))]

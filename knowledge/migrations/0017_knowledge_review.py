from django.db import migrations, models
import django.db.models.deletion


def hold_pending(apps, schema_editor):
    apps.get_model('knowledge', 'Document').objects.filter(status__in=['pending','failed','processing']).update(status='review')


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0016_department_acl')]
    operations = [migrations.AlterField(model_name="document", name="status", field=models.CharField(default="review", max_length=20)), migrations.CreateModel(name='KnowledgeReview', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('source_hash', models.CharField(max_length=64)), ('original', models.TextField()),
        ('draft', models.TextField()), ('report', models.JSONField(default=dict)),
        ('history', models.JSONField(default=list)), ('approved_hash', models.CharField(blank=True,max_length=64)),
        ('validated_hash', models.CharField(blank=True,max_length=64)), ('updated_at', models.DateTimeField(auto_now=True)),
        ('document', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='knowledge_review', to='knowledge.document')),
    ]), migrations.RunPython(hold_pending, migrations.RunPython.noop)]

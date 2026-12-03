from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('knowledge','0005_unique_queries'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name='EvaluationCase',fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('question',models.TextField(max_length=1500)),
            ('expected_terms',models.CharField(help_text='Słowa lub frazy oddzielone średnikami',max_length=1000)),
            ('enabled',models.BooleanField(default=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('expected_document',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='evaluation_cases',to='knowledge.document')),
            ('owner',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='rag_eval_cases',to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name='EvaluationResult',fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('run_id',models.UUIDField(db_index=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('answer',models.TextField()),
            ('terms_passed',models.BooleanField(default=False)),
            ('source_passed',models.BooleanField(blank=True,null=True)),
            ('elapsed_ms',models.PositiveIntegerField(default=0)),
            ('sources',models.JSONField(default=list)),
            ('error',models.TextField(blank=True)),
            ('case',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='results',to='knowledge.evaluationcase')),
        ],options={'ordering':['-created_at']}),
    ]

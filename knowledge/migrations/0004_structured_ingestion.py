from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('knowledge', '0003_business_features')]
    operations = [
        migrations.AddField('document', 'normalized_text', models.TextField(blank=True)),
        migrations.AddField('document', 'parser_version', models.PositiveIntegerField(default=0)),
        migrations.AddField('document', 'indexed_at', models.DateTimeField(null=True, blank=True)),
        migrations.AddField('chunk', 'section_title', models.CharField(max_length=255, blank=True)),
    ]

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0004_structured_ingestion')]
    operations = [
        migrations.AddField(
            model_name='querylog', name='request_key',
            field=models.CharField(blank=True, db_index=True, max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name='querylog',
            constraint=models.UniqueConstraint(fields=('owner', 'request_key'), name='unique_owner_rag_request'),
        ),
    ]

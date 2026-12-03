from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('knowledge', '0001_initial')]
    operations = [migrations.AddField(model_name='chunk', name='page_number', field=models.PositiveIntegerField(null=True, blank=True))]

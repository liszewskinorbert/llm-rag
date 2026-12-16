from django.db import migrations, models
from django.core.validators import MinValueValidator, MaxValueValidator

class Migration(migrations.Migration):
    dependencies = [('knowledge', '0019_knowledge_review_configuration')]
    operations = [
        migrations.AddField(model_name='knowledgereviewconfiguration', name='indexing_mode', field=models.CharField(max_length=16, default='manual', choices=[('manual', 'Ręczne'), ('auto', 'Automatycznie po zatwierdzeniu'), ('scheduled', 'Zewnętrzny harmonogram')], verbose_name='Tryb indeksowania')),
        migrations.AddField(model_name='knowledgereviewconfiguration', name='indexing_batch_size', field=models.PositiveSmallIntegerField(default=10, validators=[MinValueValidator(1), MaxValueValidator(20)], verbose_name='Limit dokumentów w zadaniu')),
    ]

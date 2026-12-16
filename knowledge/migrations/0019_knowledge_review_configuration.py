from django.db import migrations, models
from django.core.validators import MinValueValidator, MaxValueValidator


def create_config(apps, schema_editor):
    apps.get_model('knowledge', 'KnowledgeReviewConfiguration').objects.using(schema_editor.connection.alias).get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0018_alter_sharedcloudaiconfiguration_embedding_provider')]
    operations = [
        migrations.CreateModel(
            name='KnowledgeReviewConfiguration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('max_auto_cycles', models.PositiveSmallIntegerField(default=3, validators=[MinValueValidator(1), MaxValueValidator(10)], verbose_name='Limit automatycznych cykli scalania')),
                ('optional_suggestions', models.BooleanField(default=False, verbose_name='Pokazuj opcjonalne sugestie przy pierwszej analizie')),
            ],
            options={'verbose_name': 'Konfiguracja analizy wiedzy', 'verbose_name_plural': 'Konfiguracja analizy wiedzy', 'constraints': [models.CheckConstraint(condition=models.Q(pk=1), name='kqg_configuration_singleton')]},
        ),
        migrations.RunPython(create_config, migrations.RunPython.noop),
    ]

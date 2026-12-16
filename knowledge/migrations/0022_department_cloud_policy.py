from django.db import migrations, models
import django.db.models.deletion


def seed_policies(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Policy = apps.get_model('knowledge', 'DepartmentCloudPolicy')
    db = schema_editor.connection.alias
    for pk in Group.objects.using(db).filter(name__in=('IT', 'Marketing', 'Kadry', 'Sprzedaż', 'Zarząd')).values_list('pk', flat=True):
        Policy.objects.using(db).get_or_create(department_id=pk)


class Migration(migrations.Migration):
    dependencies = [('knowledge', '0021_embedding_cache')]
    operations = [
        migrations.CreateModel(
            name='DepartmentCloudPolicy',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('department', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='rag_cloud_policy', to='auth.group', verbose_name='Dział')),
                ('allow_rag', models.BooleanField(default=False, help_text='Zezwalaj tylko, jeśli cała wiedza działu jest dopuszczona do chmury. Nadal wymagane są ACL, profil OpenAI i zgoda przy pytaniu.', verbose_name='Zezwól na OpenAI w RAG')),
                ('allow_retry', models.BooleanField(default=False, help_text='Opcjonalna korekta odpowiedzi przy ostrzeżeniach. Może zwiększyć koszt.', verbose_name='Zezwól na jedno ponowienie OpenAI')),
                ('block_kqg', models.BooleanField(default=False, help_text='Dodatkowy zakaz. Lista KQG_CLOUD_DEPARTMENTS pozostaje nadrzędnym ograniczeniem.', verbose_name='Zablokuj chmurę KQG')),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={'verbose_name': 'Polityka chmurowa działu', 'verbose_name_plural': 'Polityki chmurowe działów', 'ordering': ['department__name']},
        ),
        migrations.RunPython(seed_policies, migrations.RunPython.noop),
    ]

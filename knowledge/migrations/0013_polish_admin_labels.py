from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('knowledge','0012_shared_cloud_configuration')]
    operations = [
        migrations.AlterModelOptions(name='document', options={'verbose_name': 'Dokument', 'verbose_name_plural': 'Dokumenty'}),
        migrations.AlterModelOptions(name='chunk', options={'verbose_name': 'Fragment dokumentu', 'verbose_name_plural': 'Fragmenty dokumentów'}),
        migrations.AlterModelOptions(name='foldersource', options={'verbose_name': 'Źródło synchronizacji', 'verbose_name_plural': 'Źródła synchronizacji'}),
        migrations.AlterModelOptions(name='answercache', options={'verbose_name': 'Zapisana odpowiedź', 'verbose_name_plural': 'Zapisane odpowiedzi'}),
        migrations.AlterModelOptions(name='querylog', options={'ordering': ['-created_at'], 'verbose_name': 'Zapytanie i odpowiedź', 'verbose_name_plural': 'Historia zapytań i odpowiedzi'}),
        migrations.AlterModelOptions(name='evaluationcase', options={'verbose_name': 'Pytanie kontrolne RAG', 'verbose_name_plural': 'Pytania kontrolne RAG'}),
        migrations.AlterModelOptions(name='evaluationresult', options={'ordering': ['-created_at'], 'verbose_name': 'Wynik testu RAG', 'verbose_name_plural': 'Wyniki testów RAG'}),
        migrations.AlterModelOptions(name='cloudaiprofile', options={'verbose_name': 'Dawny osobisty profil chmurowy', 'verbose_name_plural': 'Dawne osobiste profile chmurowe'}),
        migrations.AlterModelOptions(name='indexingjob', options={'ordering': ['-created_at'], 'verbose_name': 'Zadanie indeksowania', 'verbose_name_plural': 'Zadania indeksowania'}),
    ]

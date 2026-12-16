from django.db import migrations, models
import django.db.models.deletion
import knowledge.department_acl


def seed_groups(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for group in ("IT", "Marketing", "Kadry", "Sprzedaż", "Zarząd"):
        Group.objects.using(schema_editor.connection.alias).get_or_create(name=group)


class Migration(migrations.Migration):
    dependencies = [("knowledge", "0015_alter_cloudaiprofile_options_and_more"), ("auth", "0012_alter_user_first_name_max_length")]
    operations = [
        migrations.AddField(model_name="document", name="department",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="rag_department_documents", to="auth.group", verbose_name="Dział")),
        migrations.AddField(model_name="foldersource", name="department",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="rag_department_folders", to="auth.group", verbose_name="Dział")),
        migrations.AddField(model_name="querylog", name="acl_scope",
            field=models.CharField(blank=True, default="", max_length=64, db_index=True)),
        migrations.AddField(model_name="indexingjob", name="acl_scope",
            field=models.CharField(blank=True, default="", max_length=64, db_index=True)),
        migrations.AlterField(model_name="document", name="file",
            field=models.FileField(upload_to=knowledge.department_acl.grouped_upload_to)),
        migrations.RunPython(seed_groups, migrations.RunPython.noop),
    ]

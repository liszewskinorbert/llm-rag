from django.db import migrations, models


def seed(apps, schema_editor):
    model = apps.get_model("site_controls", "SiteDisplay")
    model.objects.using(schema_editor.connection.alias).get_or_create(pk=1)


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="SiteDisplay",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ("overview", models.BooleanField(default=False, verbose_name="Diagnostyka odpowiedzi RAG")),
                ("timings", models.BooleanField(default=False, verbose_name="Czasy etapów")),
                ("answer_quality", models.BooleanField(default=False, verbose_name="Kontrola kompletności odpowiedzi")),
                ("usage", models.BooleanField(default=False, verbose_name="Zużycie i koszt OpenAI")),
                ("stats", models.BooleanField(default=False, verbose_name="Statystyki i wykorzystanie źródeł")),
                ("quality_lab", models.BooleanField(default=False, verbose_name="Panel jakości i pytań kontrolnych")),
                ("staff_only", models.BooleanField(default=True, help_text="Jeśli wyłączysz, włączone sekcje odpowiedzi i statystyk będą widoczne też dla zalogowanych użytkowników. Panel jakości zawsze wymaga konta staff.", verbose_name="Włączoną diagnostykę pokazuj tylko zespołowi")),
            ],
            options={
                "verbose_name": "ustawienia menu i diagnostyki",
                "verbose_name_plural": "Ustawienia menu i diagnostyki",
                "constraints": [models.CheckConstraint(condition=models.Q(id=1), name="site_controls_singleton")],
            },
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]

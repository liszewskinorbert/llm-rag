from django.db import models


class SiteDisplay(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    overview = models.BooleanField("Diagnostyka odpowiedzi RAG", default=False)
    timings = models.BooleanField("Czasy etapów", default=False)
    answer_quality = models.BooleanField("Kontrola kompletności odpowiedzi", default=False)
    usage = models.BooleanField("Zużycie i koszt OpenAI", default=False)
    stats = models.BooleanField("Statystyki i wykorzystanie źródeł", default=False)
    quality_lab = models.BooleanField("Panel jakości i pytań kontrolnych", default=False)
    staff_only = models.BooleanField("Włączoną diagnostykę pokazuj tylko zespołowi", default=True,
        help_text="Jeśli wyłączysz, włączone sekcje odpowiedzi i statystyk będą widoczne też dla zalogowanych użytkowników. Panel jakości zawsze wymaga konta staff.")

    class Meta:
        verbose_name = "ustawienia menu i diagnostyki"
        verbose_name_plural = "Ustawienia menu i diagnostyki"
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="site_controls_singleton")]

    def __str__(self):
        return "Konfiguracja widoczności"

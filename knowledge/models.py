# cpu_rag department ACL v1
from django.conf import settings
from django.db import models
from .department_acl import grouped_upload_to

class Document(models.Model):
    department = models.ForeignKey("auth.Group", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="rag_department_documents", verbose_name="Dział")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rag_documents')
    file = models.FileField(upload_to=grouped_upload_to)
    filename = models.CharField(max_length=255)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    embedding_model = models.CharField(max_length=150, blank=True)
    chunk_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default='review')
    error = models.TextField(blank=True)
    index_revision = models.PositiveIntegerField(default=0)
    source_folder = models.ForeignKey('FolderSource', null=True, blank=True, on_delete=models.SET_NULL, related_name='documents')
    source_relative_path = models.CharField(max_length=1024, blank=True)
    source_sha256 = models.CharField(max_length=64, blank=True)
    content_hash = models.CharField(max_length=64, blank=True, editable=False)
    published_hash = models.CharField(max_length=64, blank=True, editable=False)
    index_mode = models.CharField(
        max_length=12, default="hybrid", choices=(("hybrid", "Tekst i AI"), ("text", "Tylko tekst")),
        editable=False,
    )
    normalized_text = models.TextField(blank=True)
    parser_version = models.PositiveIntegerField(default=0)
    indexed_at = models.DateTimeField(null=True, blank=True)
    def __str__(self):
        return self.filename

    class Meta:
        verbose_name = 'Dokument'
        verbose_name_plural = 'Dokumenty'
        indexes = [
            models.Index(fields=["department", "status", "-uploaded_at"], name="doc_dept_status_date"),
            models.Index(fields=["department", "source_sha256"], name="doc_dept_source_hash"),
            models.Index(fields=["department", "published_hash"], name="doc_dept_published_hash"),
            models.Index(fields=["source_folder", "source_relative_path"], name="doc_folder_file"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "content_hash"],
                condition=models.Q(source_folder__isnull=True, status__in=["review", "pending", "processing", "ready", "failed"])
                & ~models.Q(content_hash=""),
                name="unique_active_department_upload",
            ),
        ]

class Chunk(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='chunks')
    position = models.PositiveIntegerField()
    text = models.TextField()
    vector = models.JSONField()
    page_number = models.PositiveIntegerField(null=True, blank=True)  # PDF: numer strony, inne: brak
    section_title = models.CharField(max_length=255, blank=True)
    class Meta:
        verbose_name = 'Fragment dokumentu'
        verbose_name_plural = 'Fragmenty dokumentów'
        constraints = [models.UniqueConstraint(fields=['document', 'position'], name='unique_doc_chunk')]


class FolderSource(models.Model):
    department = models.ForeignKey("auth.Group", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="rag_department_folders", verbose_name="Dział")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rag_folders')
    # Ścieżka względna względem RAG_SYNC_ROOT; nigdy bezpośrednia ścieżka z formularza.
    relative_path = models.CharField(max_length=300)
    recursive = models.BooleanField(default=True)
    enabled = models.BooleanField(default=True)
    last_sync = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Źródło synchronizacji'
        verbose_name_plural = 'Źródła synchronizacji'
        constraints = [
            models.UniqueConstraint(fields=["owner", "department", "relative_path"], name="unique_owner_dept_folder")
        ]

    def __str__(self):
        return self.relative_path


class AnswerCache(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rag_cache')
    cache_key = models.CharField(max_length=64)
    answer = models.TextField()
    sources = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Zapisana odpowiedź'
        verbose_name_plural = 'Zapisane odpowiedzi'
        constraints = [models.UniqueConstraint(fields=['owner', 'cache_key'], name='unique_user_cache_key')]


class QueryLog(models.Model):
    # Keep evaluations when a document is removed. visible_logs rechecks this ID at read time.
    target_document_id = models.PositiveBigIntegerField(null=True, editable=False)
    acl_scope = models.CharField(max_length=64, blank=True, default='', db_index=True)
    request_key = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rag_queries')
    question = models.TextField()
    answer = models.TextField(blank=True)
    sources = models.JSONField(default=list)
    model_name = models.CharField(max_length=150)
    searched_chunks = models.PositiveIntegerField(default=0)
    selected_chunks = models.PositiveIntegerField(default=0)
    search_ms = models.PositiveIntegerField(default=0)
    generation_ms = models.PositiveIntegerField(default=0)
    total_ms = models.PositiveIntegerField(default=0)
    cache_hit = models.BooleanField(default=False)
    feedback = models.CharField(max_length=12, blank=True, choices=[('good','Poprawna'),('bad','Niepoprawna')])
    feedback_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["owner", "acl_scope", "-created_at", "-id"], name="log_owner_scope_date")]
        verbose_name = 'Zapytanie i odpowiedź'
        verbose_name_plural = 'Historia zapytań i odpowiedzi'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['owner', 'request_key'], name='unique_owner_rag_request')]


class EvaluationCase(models.Model):
    """Testowe pytanie i jawne oczekiwane słowa; nie jest to ocena semantyczna."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rag_eval_cases')
    question = models.TextField(max_length=1500)
    expected_terms = models.CharField(max_length=1000, help_text='Słowa lub frazy oddzielone średnikami')
    expected_document = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='evaluation_cases')
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.question[:100]


    class Meta:
        verbose_name = 'Pytanie kontrolne RAG'
        verbose_name_plural = 'Pytania kontrolne RAG'

class EvaluationResult(models.Model):
    case = models.ForeignKey(EvaluationCase, on_delete=models.CASCADE, related_name='results')
    run_id = models.UUIDField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    answer = models.TextField()
    terms_passed = models.BooleanField(default=False)
    source_passed = models.BooleanField(null=True, blank=True)
    elapsed_ms = models.PositiveIntegerField(default=0)
    sources = models.JSONField(default=list)
    error = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Wynik testu RAG'
        verbose_name_plural = 'Wyniki testów RAG'
        ordering = ['-created_at']


class AIConfiguration(models.Model):
    """Jedna konfiguracja systemowa. Sekrety szyfrowane, nigdy w formularzu admina."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='protected_local_ai_configurations', help_text='Właściciel chronionej konfiguracji lokalnej. Nadaj poleceniem claim_local_ai.')
    owner_uses_local = models.BooleanField(default=True, help_text='Jeśli wyłączone, właściciel korzysta ze wspólnej konfiguracji chmurowej; dostęp do ustawień lokalnych nadal wymaga hasła.')
    name = models.CharField(max_length=120, default='Konfiguracja główna', help_text='Nazwa widoczna w panelu administracyjnym.')
    is_active = models.BooleanField(default=True, verbose_name='Aktywna', help_text='Nieaktywna konfiguracja wyłącza wywołania LLM i embeddingów; nie przełącza na inne modele.')
    is_locked = models.BooleanField(default=True, verbose_name='Zablokowana', help_text='Blokuje edycję do czasu odblokowania hasłem konfiguracji.')
    change_password_hash = models.CharField(max_length=256, blank=True, editable=False, help_text='Hash hasła do ochrony zmian konfiguracji.')
    LLM_CHOICES = [('ollama', 'Ollama lokalnie'), ('openai', 'OpenAI API'), ('openai_compatible', 'API zgodne z OpenAI')]
    EMBED_CHOICES = [('ollama', 'Ollama lokalnie'), ('openai', 'OpenAI API'), ('openai_compatible', 'API zgodne z OpenAI')]
    llm_provider = models.CharField(max_length=30, choices=LLM_CHOICES, default='ollama', help_text='Model odpowiadający na pytania na podstawie fragmentów RAG: Ollama lub zewnętrzne API. Nie zmienia indeksu dokumentów.')
    embedding_provider = models.CharField(max_length=30, choices=EMBED_CHOICES, default='ollama', help_text='Model przekształcający dokumenty i pytania na wektory. Zmiana dostawcy lub modelu wymaga ponownego indeksowania dokumentów.')
    ollama_url = models.URLField(default='http://127.0.0.1:11434', help_text='Lokalny adres Ollama; w tej wersji dozwolony jest tylko localhost:11434, bez połączenia z obcymi serwerami.')
    ollama_chat_model = models.CharField(max_length=150, default='qwen2.5:1.5b', help_text='Nazwa modelu w ollama list, np. qwen2.5:1.5b. Większy model może poprawić jakość, ale zwiększa zużycie pamięci i czas odpowiedzi.')
    ollama_embed_model = models.CharField(max_length=150, default='qwen3-embedding:0.6b', help_text='Model wektorowy Ollama, np. qwen3-embedding:0.6b. Zmiana modelu wymaga ponownej indeksacji dokumentów.')
    openai_chat_model = models.CharField(max_length=150, default='gpt-4.1-mini', help_text='Identyfikator modelu OpenAI do generowania odpowiedzi, np. gpt-4.1-mini. Koszt zależy od tokenów.')
    openai_embed_model = models.CharField(max_length=150, default='text-embedding-3-small', help_text='Model wektorowy OpenAI; zmiana modelu lub wymiarów wymaga pełnej reindeksacji.')
    compatible_api_base_url = models.URLField(blank=True, help_text='Zaufany publiczny adres HTTPS kończący się na /v1')
    compatible_chat_model = models.CharField(max_length=150, blank=True, help_text='Identyfikator modelu chatu u dostawcy z API Chat Completions.')
    compatible_embed_model = models.CharField(max_length=150, blank=True, help_text='Model embeddingowy dostawcy zgodnego API; wymagany, jeżeli embeddingi używają tego dostawcy.')
    openai_key_ciphertext = models.TextField(blank=True, editable=False)
    compatible_key_ciphertext = models.TextField(blank=True, editable=False)
    # Parametry Ollama dostępne tylko gdy jedna z usług działa lokalnie.
    ollama_temperature = models.FloatField(default=0.3, blank=True, help_text='Losowość odpowiedzi: 0 = deterministycznie; wyższa = większa różnorodność, także ryzyko nieścisłości. Zalecane RAG: 0.1–0.4.')
    ollama_top_p = models.FloatField(default=0.9, blank=True, help_text='Próbkowanie nucleus: niższa wartość zawęża wybór kolejnego tokenu; 0.9 zwykle wystarcza.')
    ollama_top_k = models.PositiveIntegerField(default=40, blank=True, help_text='Ile najbardziej prawdopodobnych tokenów bierze się pod uwagę. Mniej = odpowiedzi bardziej przewidywalne.')
    ollama_min_p = models.FloatField(default=0.0, blank=True, help_text='Odrzucenie bardzo mało prawdopodobnych tokenów względem najlepszego. 0 wyłącza filtr.')
    ollama_repeat_penalty = models.FloatField(default=1.15, blank=True, help_text='Kara za powtarzanie tekstu. 1.0 brak kary; 1.1–1.2 może ograniczyć zapętlenie.')
    ollama_repeat_last_n = models.PositiveIntegerField(default=128, blank=True, help_text='Liczba ostatnich tokenów objętych karą za powtarzanie. 0 wyłącza sprawdzanie.')
    ollama_num_ctx = models.PositiveIntegerField(default=2048, blank=True, help_text='Okno kontekstu: ile tokenów model może uwzględnić. Więcej zużywa więcej RAM/VRAM.')
    ollama_num_predict = models.IntegerField(default=250, blank=True, help_text='Maksymalna liczba generowanych tokenów odpowiedzi. -1 bez limitu; dla CPU zalecane 150–350.')
    ollama_seed = models.IntegerField(null=True, blank=True, help_text='Opcjonalne ziarno losowania; ustalone ułatwia powtarzalność (nie gwarantuje identycznych odpowiedzi).')
    ollama_stop = models.TextField(blank=True, help_text='Opcjonalne sekwencje zatrzymania; po jednej w wierszu. Uważaj, by nie blokować cytowań.')
    ollama_mirostat = models.PositiveSmallIntegerField(default=0, blank=True, help_text='Algorytm Mirostat: 0 wyłączony, 1 lub 2 włączony. Zwykle zostaw 0 do testów RAG.')
    ollama_mirostat_eta = models.FloatField(default=0.1, blank=True, help_text='Szybkość dostrajania Mirostat. Istotna tylko przy mirostat 1/2.')
    ollama_mirostat_tau = models.FloatField(default=5.0, blank=True, help_text='Docelowa zaskakującość tekstu Mirostat. Istotna tylko przy mirostat 1/2.')
    ollama_keep_alive = models.CharField(max_length=32, default='5m', blank=True, help_text='Jak długo Ollama trzyma model w RAM po odpowiedzi (np. 5m, 30m, 0). Dłużej = mniej przeładowań, więcej RAM.')
    ollama_chat_extra = models.JSONField(default=dict, blank=True, help_text='Opcjonalne zaawansowane pola options dla /api/chat, np. {"num_thread": 4, "num_batch": 64}. Akceptowana jest ograniczona lista parametrów.')
    ollama_embed_extra = models.JSONField(default=dict, blank=True, help_text='Opcjonalne options modelu embeddingowego, np. {"num_thread": 4}; nie wpływają na rozmiar istniejących wektorów.')
    cloud_max_output_tokens = models.PositiveIntegerField(default=400, blank=True, help_text='Limit tokenów odpowiedzi w API chmurowym; niższy limit = zwykle niższy koszt, ale możliwość ucięcia tekstu.')
    openai_extra = models.JSONField(default=dict, blank=True, help_text='Opcjonalne pola Responses API, np. {"temperature": 0.2}; część modeli nie obsługuje wszystkich parametrów.')
    compatible_extra = models.JSONField(default=dict, blank=True, help_text='Opcjonalne pola Chat Completions, np. {"temperature": 0.2, "top_p": 0.9}.')
    embedding_api_extra = models.JSONField(default=dict, blank=True, help_text='Opcjonalne pola API embeddingów, np. {"dimensions": 1024}; zmiana wymiarów wymaga pełnej reindeksacji.')
    revision = models.PositiveIntegerField(default=1, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Chroniona konfiguracja lokalnej Ollama'
        verbose_name_plural = 'Chroniona konfiguracja lokalnej Ollama'
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name='ai_configuration_singleton_pk1')]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Jedna globalna konfiguracja; dodatkowo ograniczenie CHECK w bazie.
        if self.pk not in (None, 1):
            raise ValueError('Dozwolony jest tylko rekord konfiguracji AI o ID=1.')
        self.pk = 1
        if self.pk and AIConfiguration.objects.filter(pk=self.pk).exists():
            previous = AIConfiguration.objects.get(pk=self.pk)
            tracked = ('name', 'is_active', 'llm_provider', 'embedding_provider', 'ollama_url', 'ollama_chat_model',
                       'ollama_embed_model', 'openai_chat_model', 'openai_embed_model',
                       'compatible_api_base_url', 'compatible_chat_model', 'compatible_embed_model',
                       'ollama_temperature','ollama_top_p','ollama_top_k','ollama_min_p',
                       'ollama_repeat_penalty','ollama_repeat_last_n','ollama_num_ctx',
                       'ollama_num_predict','ollama_seed','ollama_stop','ollama_mirostat',
                       'ollama_mirostat_eta','ollama_mirostat_tau','ollama_keep_alive',
                       'ollama_chat_extra','ollama_embed_extra','cloud_max_output_tokens',
                       'openai_extra','compatible_extra','embedding_api_extra',
                       'openai_key_ciphertext', 'compatible_key_ciphertext')
            if any(getattr(previous, key) != getattr(self, key) for key in tracked):
                self.revision = previous.revision + 1
        super().save(*args, **kwargs)



class CloudAIProfile(models.Model):
    """Oddzielne ustawienia chmury każdego administratora. Nie zawierają lokalnych sekretów."""
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='cloud_ai_profile')
    name = models.CharField(max_length=120, default='Moje modele chmurowe')
    is_active = models.BooleanField(default=True, verbose_name='Aktywna')
    # Właściciel lokalnej konfiguracji może korzystać z lokalnego trybu.
    mode = models.CharField(max_length=10, choices=[('cloud','Chmura API'), ('local','Lokalna Ollama (tylko właściciel)')], default='cloud')
    llm_provider = models.CharField(max_length=30, choices=[('openai','OpenAI'),('openai_compatible','Zgodne API')], default='openai')
    embedding_provider = models.CharField(max_length=30, choices=[('openai','OpenAI'),('openai_compatible','Zgodne API')], default='openai')
    openai_chat_model = models.CharField(max_length=150, default='gpt-4.1-mini', help_text='Model odpowiedzi w API OpenAI.')
    openai_embed_model = models.CharField(max_length=150, default='text-embedding-3-small', help_text='Model wektorowy OpenAI; zmiana wymaga ponownego indeksowania dokumentów.')
    compatible_api_base_url = models.URLField(blank=True, help_text='Publiczny adres HTTPS do /v1.')
    compatible_chat_model = models.CharField(max_length=150, blank=True)
    compatible_embed_model = models.CharField(max_length=150, blank=True)
    openai_key_ciphertext = models.TextField(blank=True, editable=False)
    compatible_key_ciphertext = models.TextField(blank=True, editable=False)
    cloud_max_output_tokens = models.PositiveIntegerField(default=400, help_text='Maksymalna liczba tokenów odpowiedzi z API.')
    openai_extra = models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry OpenAI Responses (JSON).')
    compatible_extra = models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry Chat Completions (JSON).')
    embedding_api_extra = models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry embeddingów (JSON).')
    revision = models.PositiveIntegerField(default=1, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Dawny osobisty profil chmurowy'
        verbose_name_plural = 'Dawne osobiste profile chmurowe'
        verbose_name = 'Moja konfiguracja chmurowa'
        verbose_name_plural = 'Moje konfiguracje chmurowe'

    def __str__(self):
        return f'{self.name} ({self.owner})'

    def save(self, *args, **kwargs):
        if self.owner_id and (not self.owner.is_staff or not self.owner.is_active):
            raise ValueError('Konfiguracja chmurowa wymaga aktywnego administratora Django.')
        if self.pk:
            old = type(self).objects.filter(pk=self.pk).first()
            if old:
                tracked = ('name','is_active','mode','llm_provider','embedding_provider',
                           'openai_chat_model','openai_embed_model','compatible_api_base_url',
                           'compatible_chat_model','compatible_embed_model','openai_key_ciphertext',
                           'compatible_key_ciphertext','cloud_max_output_tokens','openai_extra',
                           'compatible_extra','embedding_api_extra')
                if any(getattr(old, k) != getattr(self, k) for k in tracked):
                    self.revision = old.revision + 1
        super().save(*args, **kwargs)

class SharedCloudAIConfiguration(models.Model):
    """Jeden wspólny profil chmurowy dla wszystkich administratorów."""
    name = models.CharField(max_length=120, default='Wspólna konfiguracja chmurowa')
    is_active = models.BooleanField(default=True, verbose_name='Aktywna')
    llm_provider = models.CharField(max_length=30, choices=[('openai','OpenAI'),('openai_compatible','Zgodne API')], default='openai')
    embedding_provider = models.CharField(max_length=30, choices=[('openai','OpenAI'),('openai_compatible','Zgodne API'),('ollama','Ollama lokalnie (istniejące embeddingi)')], default='openai')
    openai_chat_model = models.CharField(max_length=150, default='gpt-4.1-mini', help_text='Model odpowiedzi w API OpenAI.')
    openai_embed_model = models.CharField(max_length=150, default='text-embedding-3-small', help_text='Model wektorowy OpenAI; zmiana wymaga ponownego indeksowania dokumentów.')
    compatible_api_base_url = models.URLField(blank=True, help_text='Publiczny adres HTTPS do /v1.')
    compatible_chat_model = models.CharField(max_length=150, blank=True)
    compatible_embed_model = models.CharField(max_length=150, blank=True)
    openai_key_ciphertext = models.TextField(blank=True, editable=False)
    compatible_key_ciphertext = models.TextField(blank=True, editable=False)
    cloud_max_output_tokens = models.PositiveIntegerField(default=400, help_text='Maksymalna liczba tokenów odpowiedzi z API.')
    openai_extra = models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry OpenAI Responses (JSON).')
    compatible_extra = models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry Chat Completions (JSON).')
    embedding_api_extra = models.JSONField(default=dict, blank=True, help_text='Dodatkowe parametry embeddingów (JSON).')
    revision = models.PositiveIntegerField(default=1, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Wspólna konfiguracja chmurowa'
        verbose_name_plural = 'Wspólna konfiguracja chmurowa'
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name='shared_cloud_ai_singleton_pk1')]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.pk not in (None, 1):
            raise ValueError('Dozwolony jest tylko jeden wspólny rekord konfiguracji chmurowej.')
        self.pk = 1
        old = type(self).objects.filter(pk=1).first()
        if old:
            tracked = ('name', 'is_active', 'llm_provider', 'embedding_provider',
                       'openai_chat_model', 'openai_embed_model', 'compatible_api_base_url',
                       'compatible_chat_model', 'compatible_embed_model', 'openai_key_ciphertext',
                       'compatible_key_ciphertext', 'cloud_max_output_tokens', 'openai_extra',
                       'compatible_extra', 'embedding_api_extra')
            if any(getattr(old, key) != getattr(self, key) for key in tracked):
                self.revision = old.revision + 1
        super().save(*args, **kwargs)

class IndexingJob(models.Model):
    acl_scope = models.CharField(max_length=64, blank=True, default='', db_index=True)
    """Historia uruchomień indeksowania z poziomu przeglądarki.

    Tylko jeden aktywny proces na użytkownika; praca trwa w osobnym
    procesie Django, nie wewnątrz żądania HTTP.
    """
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rag_index_jobs')
    status = models.CharField(max_length=16, default='queued', choices=[
        ('queued', 'Oczekuje'), ('running', 'W trakcie'),
        ('completed', 'Zakończono'), ('failed', 'Błąd'),
    ])
    limit = models.PositiveSmallIntegerField(default=10)
    retry_failed = models.BooleanField(default=False)
    document_ids = models.JSONField(default=list, blank=True, editable=False)
    total = models.PositiveIntegerField(default=0)
    succeeded = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    output = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Zadanie indeksowania'
        verbose_name_plural = 'Zadania indeksowania'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['owner'],
            condition=models.Q(status__in=['queued', 'running']),
            name='unique_active_index_job_per_user',
        )]

    def __str__(self):
        return f'Indeksowanie #{self.pk} ({self.get_status_display()})'


class KnowledgeReview(models.Model):
    document = models.OneToOneField(Document, on_delete=models.CASCADE, related_name='knowledge_review')
    source_hash = models.CharField(max_length=64)
    original = models.TextField()
    draft = models.TextField()
    report = models.JSONField(default=dict)
    history = models.JSONField(default=list)
    approved_hash = models.CharField(max_length=64, blank=True)
    validated_hash = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class KnowledgeReviewConfiguration(models.Model):
    """Singleton, managed by the superuser in Django admin."""
    from django.core.validators import MinValueValidator, MaxValueValidator
    max_auto_cycles = models.PositiveSmallIntegerField(default=3, validators=[MinValueValidator(1), MaxValueValidator(10)], verbose_name='Limit automatycznych cykli scalania')
    optional_suggestions = models.BooleanField(default=False, verbose_name='Pokazuj opcjonalne sugestie przy pierwszej analizie')
    indexing_mode = models.CharField(max_length=16, default='manual', choices=[('manual', 'Ręczne'), ('auto', 'Automatycznie po zatwierdzeniu'), ('scheduled', 'Zewnętrzny harmonogram')], verbose_name='Tryb indeksowania')
    indexing_batch_size = models.PositiveSmallIntegerField(default=10, validators=[MinValueValidator(1), MaxValueValidator(20)], verbose_name='Limit dokumentów w zadaniu')

    class Meta:
        verbose_name = 'Konfiguracja analizy wiedzy'
        verbose_name_plural = 'Konfiguracja analizy wiedzy'
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name='kqg_configuration_singleton')]

    def __str__(self):
        return 'Knowledge Quality Gate'

    def save(self, *args, **kwargs):
        self.pk = 1
        self.full_clean()
        super().save(*args, **kwargs)


class EmbeddingCacheEntry(models.Model):
    key = models.CharField(max_length=64, primary_key=True, serialize=False)
    scope = models.CharField(max_length=64, db_index=True)
    signature = models.CharField(max_length=64, db_index=True)
    vector = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Wektor cache embeddingów'
        verbose_name_plural = 'Wektory cache embeddingów'


class DepartmentCloudPolicy(models.Model):
    """Independent, fail-closed RAG cloud permission; KQG may be restricted here."""
    department = models.OneToOneField('auth.Group', on_delete=models.CASCADE,
                                      related_name='rag_cloud_policy', verbose_name='Dział')
    allow_rag = models.BooleanField(default=False, verbose_name='Zezwól na OpenAI w RAG',
        help_text='Zezwalaj tylko, jeśli cała wiedza działu jest dopuszczona do chmury. Nadal wymagane są ACL, profil OpenAI i zgoda przy pytaniu.')
    allow_retry = models.BooleanField(default=False, verbose_name='Zezwól na jedno ponowienie OpenAI',
        help_text='Opcjonalna korekta odpowiedzi przy ostrzeżeniach. Może zwiększyć koszt.')
    block_kqg = models.BooleanField(default=False, verbose_name='Zablokuj chmurę KQG',
        help_text='Dodatkowy zakaz. Lista KQG_CLOUD_DEPARTMENTS pozostaje nadrzędnym ograniczeniem.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Polityka chmurowa działu'
        verbose_name_plural = 'Polityki chmurowe działów'
        ordering = ['department__name']

    def __str__(self):
        return self.department.name

    def clean(self):
        from django.core.exceptions import ValidationError
        from .department_acl import DEPARTMENTS
        if self.department_id and self.department.name not in DEPARTMENTS:
            raise ValidationError({'department': 'Wybierz obsługiwany dział.'})
        if self.allow_retry and not self.allow_rag:
            raise ValidationError({'allow_retry': 'Ponowienie wymaga zezwolenia na RAG.'})


class BenchmarkRun(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    started = models.DateTimeField(auto_now_add=True)
    label = models.CharField(max_length=80)
    suite = models.CharField(max_length=64, db_index=True)
    corpus = models.CharField(max_length=64)
    config = models.JSONField(default=dict)
    cases = models.JSONField(default=list)
    rows = models.JSONField(default=list)
    state = models.CharField(max_length=16, default='running')
    baseline = models.PositiveIntegerField(null=True)

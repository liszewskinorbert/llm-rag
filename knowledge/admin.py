# cpu_rag department ACL v1
from django.contrib import admin
from .department_acl import DEPARTMENTS

class PolishLabelsMixin:
    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        labels = {
            'owner': 'Użytkownik', 'filename': 'Nazwa pliku',
            'file': 'Plik', 'document': 'Dokument', 'position': 'Numer fragmentu',
            'status': 'Status', 'chunk_count': 'Liczba fragmentów',
            'uploaded_at': 'Data dodania', 'embedding_model': 'Model embeddingów',
            'question': 'Pytanie', 'answer': 'Odpowiedź', 'sources': 'Źródła',
            'created_at': 'Data utworzenia', 'relative_path': 'Ścieżka katalogu',
            'enabled': 'Włączone', 'last_sync': 'Ostatnia synchronizacja',
            'model_name': 'Model', 'feedback': 'Ocena',
            'total_ms': 'Czas odpowiedzi (ms)', 'cache_hit': 'Z pamięci podręcznej',
            'expected_terms': 'Oczekiwane słowa', 'expected_document': 'Oczekiwany dokument',
        }
        for key, field in form.base_fields.items():
            if key in labels:
                field.label = labels[key]
        return form
from .models import Document, Chunk
@admin.register(Document)
class DocumentAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('filename', 'owner', 'department', 'status', 'chunk_count', 'uploaded_at')
    def has_add_permission(self, request):
        return False  # Upload only via the department-aware application.
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'department':
            from django.contrib.auth.models import Group
            kwargs['queryset'] = Group.objects.filter(name__in=DEPARTMENTS)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    list_filter = ('status',)
    readonly_fields = ('filename', 'owner', 'status', 'chunk_count', 'embedding_model', 'error', 'file', 'source_folder', 'source_relative_path', 'source_sha256', 'normalized_text', 'index_revision', 'parser_version', 'indexed_at')
@admin.register(Chunk)
class ChunkAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('document', 'position')
from .models import QueryLog, AnswerCache, FolderSource

@admin.register(QueryLog)
class QueryLogAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('owner', 'model_name', 'total_ms', 'cache_hit', 'feedback', 'created_at')
    list_filter = ('model_name', 'cache_hit', 'feedback')
    readonly_fields = ('owner','question','answer','sources','model_name','searched_chunks', 'selected_chunks','search_ms','generation_ms','total_ms','cache_hit','created_at')

@admin.register(FolderSource)
class FolderSourceAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('owner','department','relative_path','enabled','last_sync')
    def has_add_permission(self, request):
        return False  # Configure under Foldery; validates disk paths.
    readonly_fields = ('owner','department','relative_path','recursive','last_sync','last_error')

@admin.register(AnswerCache)
class AnswerCacheAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('owner','created_at')

from .models import EvaluationCase, EvaluationResult

@admin.register(EvaluationCase)
class EvaluationCaseAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('owner','question','expected_terms','expected_document','enabled')
    list_filter = ('enabled',)

@admin.register(EvaluationResult)
class EvaluationResultAdmin(PolishLabelsMixin, admin.ModelAdmin):
    list_display = ('case','run_id','terms_passed','source_passed','elapsed_ms','created_at')
    readonly_fields = ('case','run_id','answer','terms_passed','source_passed','elapsed_ms','sources','error','created_at')
    def has_add_permission(self, request):
        return False

# v4.11: dwie oddzielne przestrzenie uprawnień. Chmura = osobiste konto admina,
# lokalna Ollama = jeden chroniony zasób produktu, dostępny właścicielowi po haśle.
from django import forms
from django.contrib import messages
from django.contrib.auth.hashers import make_password, check_password
from django.http import HttpResponseForbidden, Http404
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone
from .models import AIConfiguration, SharedCloudAIConfiguration
from .secret_store import encrypt_secret
from .ai_providers import test_configuration, ai_scope, AIProviderError
from .ai_options import validate_runtime, validate_extra, OPENAI_ALLOWED, COMPAT_ALLOWED, EMBED_ALLOWED



# Nazwy pól widoczne w panelu; nie zmieniają nazw kolumn SQL ani struktury bazy.
ADMIN_FIELD_LABELS = {
    'owner': 'Użytkownik / właściciel',
    'document': 'Dokument', 'filename': 'Nazwa pliku', 'status': 'Status',
    'chunk_count': 'Liczba fragmentów', 'uploaded_at': 'Data dodania',
    'created_at': 'Data utworzenia', 'updated_at': 'Ostatnia zmiana',
    'name': 'Nazwa konfiguracji', 'is_active': 'Aktywna',
    'owner_uses_local': 'Właściciel korzysta z lokalnej Ollama',
    'ollama_url': 'Adres serwera Ollama',
    'ollama_chat_model': 'Lokalny model odpowiedzi',
    'ollama_embed_model': 'Lokalny model embeddingów',
    'ollama_temperature': 'Temperatura', 'ollama_top_p': 'Top P',
    'ollama_top_k': 'Top K', 'ollama_min_p': 'Min P',
    'ollama_repeat_penalty': 'Kara za powtórzenia',
    'ollama_repeat_last_n': 'Okno sprawdzania powtórzeń',
    'ollama_num_ctx': 'Długość kontekstu',
    'ollama_num_predict': 'Limit tokenów odpowiedzi',
    'ollama_seed': 'Ziarno losowania', 'ollama_stop': 'Sekwencje zatrzymania',
    'ollama_mirostat': 'Tryb Mirostat',
    'ollama_mirostat_eta': 'Mirostat ETA', 'ollama_mirostat_tau': 'Mirostat TAU',
    'ollama_keep_alive': 'Czas przechowywania w RAM',
    'ollama_chat_extra': 'Dodatkowe ustawienia lokalnego LLM (JSON)',
    'ollama_embed_extra': 'Dodatkowe ustawienia lokalnych embeddingów (JSON)',
    'llm_provider': 'Dostawca modelu odpowiedzi',
    'embedding_provider': 'Dostawca modelu embeddingów',
    'openai_chat_model': 'Model odpowiedzi OpenAI',
    'openai_embed_model': 'Model embeddingów OpenAI',
    'compatible_api_base_url': 'Adres zewnętrznego API',
    'compatible_chat_model': 'Model odpowiedzi zgodnego API',
    'compatible_embed_model': 'Model embeddingów zgodnego API',
    'cloud_max_output_tokens': 'Limit tokenów chmury',
    'openai_extra': 'Dodatkowe parametry OpenAI (JSON)',
    'compatible_extra': 'Dodatkowe parametry zgodnego API (JSON)',
    'embedding_api_extra': 'Dodatkowe parametry embeddingów (JSON)',
    'revision': 'Wersja ustawień', 'updated_at': 'Data aktualizacji',
}

def polish_form_fields(form):
    for key, field in form.base_fields.items():
        if key in ADMIN_FIELD_LABELS:
            field.label = ADMIN_FIELD_LABELS[key]
    return form

class SharedCloudAIForm(forms.ModelForm):
    openai_new_key = forms.CharField(label='Nowy klucz OpenAI', required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text='Opcjonalnie. Puste pole zachowuje zaszyfrowany klucz. Klucz nie jest jawny nawet dla administratorów.')
    compatible_new_key = forms.CharField(label='Nowy klucz zgodnego API', required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text='Opcjonalnie. Puste pole zachowuje zaszyfrowany klucz.')

    class Meta:
        model = SharedCloudAIConfiguration
        exclude = ('openai_key_ciphertext','compatible_key_ciphertext', 'revision','updated_at')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['llm_provider'].widget = forms.RadioSelect(choices=self.fields['llm_provider'].choices)
        self.fields['embedding_provider'].widget = forms.RadioSelect(choices=self.fields['embedding_provider'].choices)
        for field_name, field in self.fields.items():
            if field_name in ADMIN_FIELD_LABELS:
                field.label = ADMIN_FIELD_LABELS[field_name]

    def clean(self):
        cleaned = super().clean()
        if (cleaned.get('llm_provider') == 'openai_compatible' or
            cleaned.get('embedding_provider') == 'openai_compatible') and not cleaned.get('compatible_api_base_url'):
            self.add_error('compatible_api_base_url', 'Podaj publiczny adres HTTPS zgodnego API.')
        if cleaned.get('llm_provider') == 'openai_compatible' and not cleaned.get('compatible_chat_model'):
            self.add_error('compatible_chat_model', 'Podaj model odpowiedzi.')
        if cleaned.get('embedding_provider') == 'openai_compatible' and not cleaned.get('compatible_embed_model'):
            self.add_error('compatible_embed_model', 'Podaj model embeddingów.')
        for field, allowed in [('openai_extra', OPENAI_ALLOWED), ('compatible_extra', COMPAT_ALLOWED),
                               ('embedding_api_extra', EMBED_ALLOWED)]:
            if field in cleaned:
                try:
                    validate_extra(cleaned[field], allowed, field)
                except forms.ValidationError as e:
                    self.add_error(field, e)
        return cleaned


@admin.register(SharedCloudAIConfiguration)
class SharedCloudAIAdmin(admin.ModelAdmin):
    form = SharedCloudAIForm
    change_form_template = 'admin/knowledge/sharedcloudaiconfiguration/change_form.html'
    fields = ('name','is_active','llm_provider','embedding_provider',
              'openai_chat_model','openai_embed_model','openai_new_key',
              'compatible_api_base_url','compatible_chat_model','compatible_embed_model','compatible_new_key',
              'cloud_max_output_tokens','openai_extra','compatible_extra','embedding_api_extra',
              'revision','updated_at')
    readonly_fields = ('revision','updated_at')
    list_display = ('name','is_active','updated_at')

    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        extra_context = dict(extra_context or {})
        # Link do chronionej konfiguracji widoczny wyłącznie dla jej właściciela.
        extra_context['local_ai_owner'] = AIConfiguration.objects.filter(pk=1, owner=request.user).exists()
        return super().changeform_view(request, object_id, form_url, extra_context)

    def has_module_permission(self, request):
        return bool(request.user.is_authenticated and request.user.is_active and request.user.is_staff)
    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)
    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)
    def has_add_permission(self, request):
        return self.has_module_permission(request) and not SharedCloudAIConfiguration.objects.filter(pk=1).exists()
    def has_delete_permission(self, request, obj=None):
        return False
    def save_model(self, request, obj, form, change):
        if form.cleaned_data.get('openai_new_key'):
            obj.openai_key_ciphertext = encrypt_secret(form.cleaned_data['openai_new_key'])
        if form.cleaned_data.get('compatible_new_key'):
            obj.compatible_key_ciphertext = encrypt_secret(form.cleaned_data['compatible_new_key'])
        super().save_model(request, obj, form, change)
    def changelist_view(self, request, extra_context=None):
        if SharedCloudAIConfiguration.objects.filter(pk=1).exists():
            return redirect('admin:knowledge_sharedcloudaiconfiguration_change',1)
        return redirect('admin:knowledge_sharedcloudaiconfiguration_add')
    def get_urls(self):
        return [path('test/', self.admin_site.admin_view(self.test_view),
                     name='knowledge_sharedcloudaiconfiguration_test')] + super().get_urls()
    def test_view(self, request):
        if not self.has_module_permission(request):
            return HttpResponseForbidden('Brak uprawnień.')
        cfg = SharedCloudAIConfiguration.objects.filter(pk=1).first()
        if cfg is None:
            raise Http404
        result, error = None, None
        if request.method == 'POST':
            try:
                from .ai_providers import shared_cloud_test_scope
                with shared_cloud_test_scope():
                    result = test_configuration(test_llm=request.POST.get('llm')=='on',
                                                test_embeddings=request.POST.get('embeddings')=='on')
            except AIProviderError as exc:
                error = str(exc)
            except Exception:
                error = 'Nie udało się wykonać testu. Sprawdź log Django.'
        return render(request, 'admin/knowledge/aiconfiguration/test.html', {
            **self.admin_site.each_context(request), 'title':'Test wspólnego API',
            'config':cfg, 'result':result, 'error':error,
            'change_url':reverse('admin:knowledge_sharedcloudaiconfiguration_change',args=[1]),
        })


class LocalAIForm(forms.ModelForm):
    confirm_password = forms.CharField(label='Hasło do zatwierdzenia zmian lokalnego LLM',
        required=True, widget=forms.PasswordInput(render_value=False),
        help_text='Wymagane przy każdym zapisie ustawień chronionego modelu.')
    class Meta:
        model = AIConfiguration
        fields = ('name','is_active','owner_uses_local','ollama_url','ollama_chat_model','ollama_embed_model',
                  'ollama_temperature','ollama_top_p','ollama_top_k','ollama_min_p',
                  'ollama_repeat_penalty','ollama_repeat_last_n','ollama_num_ctx',
                  'ollama_num_predict','ollama_seed','ollama_stop','ollama_mirostat',
                  'ollama_mirostat_eta','ollama_mirostat_tau','ollama_keep_alive',
                  'ollama_chat_extra','ollama_embed_extra')
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if field_name in ADMIN_FIELD_LABELS:
                field.label = ADMIN_FIELD_LABELS[field_name]

    def clean(self):
        data = super().clean()
        if self.instance.pk and not check_password(data.get('confirm_password',''), self.instance.change_password_hash):
            self.add_error('confirm_password', 'Niepoprawne hasło lokalnej konfiguracji.')
        try:
            # Lokalny formularz nie może wyzerować ustawień API, potrzebnych do walidacji obiektu.
            validate_runtime(self.instance)
        except forms.ValidationError as exc:
            self.add_error(None, exc)
        return data


@admin.register(AIConfiguration)
class ProtectedLocalAIAdmin(admin.ModelAdmin):
    form = LocalAIForm
    change_form_template = 'admin/knowledge/aiconfiguration/change_form.html'
    fields = ('name','is_active','owner_uses_local','ollama_url','ollama_chat_model','ollama_embed_model',
              'ollama_temperature','ollama_top_p','ollama_top_k','ollama_min_p',
              'ollama_repeat_penalty','ollama_repeat_last_n','ollama_num_ctx',
              'ollama_num_predict','ollama_seed','ollama_stop','ollama_mirostat',
              'ollama_mirostat_eta','ollama_mirostat_tau','ollama_keep_alive',
              'ollama_chat_extra','ollama_embed_extra','confirm_password')
    list_display = ('name','owner','is_active')
    def _owner(self, request):
        return (request.user.is_authenticated and request.user.is_active and
                request.user.is_staff and AIConfiguration.objects.filter(pk=1, owner=request.user).exists())
    def has_module_permission(self, request):
        return bool(self._owner(request))
    def has_view_permission(self, request, obj=None):
        return bool(self._owner(request)) and (obj is None or obj.owner_id == request.user.pk)
    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)
    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False
    def get_queryset(self, request):
        return super().get_queryset(request).filter(owner=request.user)
    def _unlocked(self, request):
        key = request.session.get('local_ai_unlock')
        return key and key.get('user') == request.user.pk and (timezone.now().timestamp() - key.get('at',0)) < 600
    def changelist_view(self, request, extra_context=None):
        if not self._owner(request):
            raise Http404
        return redirect('admin:knowledge_aiconfiguration_security')
    def change_view(self, request, object_id, form_url='', extra_context=None):
        if not self._owner(request) or str(object_id) != '1':
            raise Http404
        if not self._unlocked(request):
            return redirect('admin:knowledge_aiconfiguration_security')
        return super().change_view(request, object_id, form_url, extra_context)
    def get_urls(self):
        return [path('security/',self.admin_site.admin_view(self.security_view),name='knowledge_aiconfiguration_security'),
                path('test/',self.admin_site.admin_view(self.test_view),name='knowledge_aiconfiguration_test')] + super().get_urls()
    def security_view(self, request):
        if not self._owner(request):
            raise Http404
        cfg = AIConfiguration.objects.get(pk=1)
        error = None
        if request.method=='POST':
            action = request.POST.get('action')
            if action=='lock':
                request.session.pop('local_ai_unlock',None)
                messages.success(request,'Dostęp do lokalnego LLM zablokowany.')
                return redirect('admin:index')
            password=request.POST.get('password','')
            if not cfg.change_password_hash:
                if action=='setup' and len(password)>=12 and password==request.POST.get('repeat_password'):
                    cfg.change_password_hash=make_password(password)
                    cfg.save(update_fields=['change_password_hash'])
                    messages.success(request,'Hasło lokalnego LLM ustawione.')
                    return redirect('admin:knowledge_aiconfiguration_security')
                error='Podaj dwukrotnie hasło (minimum 12 znaków).'
            elif not check_password(password,cfg.change_password_hash):
                error='Niepoprawne hasło.'
            elif action=='unlock':
                request.session['local_ai_unlock']={'user':request.user.pk,'at':timezone.now().timestamp()}
                request.session.modified=True
                return redirect('admin:knowledge_aiconfiguration_change',1)
            elif action=='rotate':
                new=request.POST.get('new_password','')
                if len(new)>=12 and new==request.POST.get('repeat_password'):
                    cfg.change_password_hash=make_password(new)
                    cfg.save(update_fields=['change_password_hash'])
                    request.session.pop('local_ai_unlock',None)
                    messages.success(request,'Hasło zmienione, dostęp zablokowany.')
                    return redirect('admin:knowledge_aiconfiguration_security')
                error='Nowe hasło musi mieć min. 12 znaków i oba pola muszą być jednakowe.'
        return render(request,'admin/knowledge/aiconfiguration/security.html',{
            **self.admin_site.each_context(request), 'title':'Dostęp do chronionego lokalnego LLM',
            'config':cfg, 'error':error,'unlocked':self._unlocked(request)})
    def test_view(self, request):
        if not self._owner(request):
            raise Http404
        if not self._unlocked(request):
            return redirect('admin:knowledge_aiconfiguration_security')
        result,error=None,None
        if request.method=='POST':
            try:
                with ai_scope(request.user):
                    # Test lokalnej konfiguracji bez względu na chmurowy wybór właściciela.
                    from .ai_providers import local_test_scope
                    with local_test_scope():
                        result=test_configuration(test_llm=request.POST.get('llm')=='on',
                                                  test_embeddings=request.POST.get('embeddings')=='on')
            except AIProviderError as exc:
                error=str(exc)
            except Exception:
                error='Błąd testu. Sprawdź log Django.'
        cfg=AIConfiguration.objects.get(pk=1)
        return render(request,'admin/knowledge/aiconfiguration/test.html',{
            **self.admin_site.each_context(request),'title':'Test lokalnej Ollama',
            'config':cfg, 'result':result,'error':error,
            'change_url':reverse('admin:knowledge_aiconfiguration_change',args=[1]),
        })


from .models import KnowledgeReviewConfiguration

@admin.register(KnowledgeReviewConfiguration)
class KnowledgeReviewConfigurationAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'max_auto_cycles', 'optional_suggestions', 'indexing_mode', 'indexing_batch_size')
    def has_add_permission(self, request):
        return request.user.is_superuser and not KnowledgeReviewConfiguration.objects.exists()
    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser
    def has_delete_permission(self, request, obj=None):
        return False


from .models import DepartmentCloudPolicy


@admin.register(DepartmentCloudPolicy)
class DepartmentCloudPolicyAdmin(admin.ModelAdmin):
    list_display = ('department', 'allow_rag', 'allow_retry', 'kqg_effective', 'updated_at')
    list_filter = ('allow_rag', 'allow_retry', 'block_kqg')
    readonly_fields = ('kqg_effective', 'updated_at')
    fields = ('department', 'allow_rag', 'allow_retry', 'block_kqg', 'kqg_effective', 'updated_at')

    def _allowed(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_module_permission(self, request):
        return self._allowed(request)

    def has_view_permission(self, request, obj=None):
        return self._allowed(request)

    def has_change_permission(self, request, obj=None):
        return self._allowed(request)

    def has_add_permission(self, request):
        return self._allowed(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('department').filter(department__name__in=DEPARTMENTS) if self._allowed(request) else super().get_queryset(request).none()

    def get_readonly_fields(self, request, obj=None):
        # Do not transfer an existing approval to a different department.
        return (*self.readonly_fields, 'department') if obj else self.readonly_fields

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'department':
            from django.contrib.auth.models import Group
            kwargs['queryset'] = Group.objects.filter(name__in=DEPARTMENTS)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description='KQG: efektywna zgoda', boolean=True)
    def kqg_effective(self, obj):
        from django.conf import settings
        if not obj or not obj.department_id:
            return False
        return not obj.block_kqg and obj.department.name in getattr(settings, 'KQG_CLOUD_DEPARTMENTS', ())

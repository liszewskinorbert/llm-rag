"""Cloud RAG gateway. Local retrieval is separate from explicitly authorized generation."""
from dataclasses import dataclass, field
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
import requests
from . import ai_providers as ai
from .department_acl import DEPARTMENTS, department_filter, scope_token, sources_allowed
from .models import AIConfiguration, Chunk, DepartmentCloudPolicy, SharedCloudAIConfiguration
from .routing_core import (VERSION, CLOUD_GUIDANCE, RETRY_GUIDANCE, canonical_hash,
                           contains_potential_secret, normalize_model, safe_openai_extra,
                           route_allowed, parse_openai_response, cloud_cache_key)
from .secret_store import decrypt_secret
from .usage_monitor import tracked_post


@dataclass
class Route:
    allowed: bool = False
    reason: str = 'Brak zgody na chmurę dla bieżącego pytania.'
    departments: tuple = ()
    model: str = ''
    retry: bool = False
    extra: dict = field(default_factory=dict, repr=False)
    limit: int = 0
    revision: int = 0
    policy_signature: str = ''
    credential: str = field(default='', repr=False)

    def signature(self):
        return canonical_hash([self.model, self.revision, self.limit, self.extra,
                               self.policy_signature, canonical_hash(self.credential)])


def configured_model(user):
    """Inspect the user's chosen configuration before forcing local retrieval."""
    try:
        with ai.ai_scope(user):
            return {'provider': ai.llm_provider(), 'model': ai.llm_identifier()}
    except (ai.AIProviderError, KeyError, ValueError):
        return {'provider': 'unavailable', 'model': 'Brak aktywnego profilu użytkownika'}


def render_context(selected):
    """The only supported RAG context format; exact source data, in citation order."""
    return '\n\n'.join(
        f'[{i}] {c.document.filename}' +
        (f', strona {c.page_number}' if c.page_number else '') +
        f', sekcja {c.section_title or "bez nagłówka"}, fragment {c.position+1}:\n{c.text}'
        for i, (_, _, c, _) in enumerate(selected, 1))


def _fresh_selection(user, selected, sources, acl_at_start):
    """Re-read every chunk, document, ACL and version before external transmission."""
    current_user = get_user_model().objects.filter(pk=user.pk, is_active=True).first()
    if current_user is None or scope_token(current_user) != acl_at_start or not sources_allowed(current_user, sources):
        raise PermissionDenied('Uprawnienia do dokumentów uległy zmianie.')
    chunks = [c for _, _, c, _ in selected]
    if [(c.document_id, c.pk) for c in chunks] != [(s.get('document_id'), s.get('chunk_id')) for s in sources]:
        raise PermissionDenied('Źródła i kontekst są niespójne.')
    ids = {c.pk for c in chunks}
    current = {c.pk: c for c in Chunk.objects.filter(department_filter(current_user, 'document__'),
                  pk__in=ids, document__status='ready').select_related('document', 'document__department')}
    if set(current) != ids:
        raise PermissionDenied('Dokumenty kontekstu uległy zmianie.')
    def fingerprint(c):
        d = c.document
        return (c.document_id, c.text, c.position, c.page_number, c.section_title,
                d.department_id, d.index_revision, d.filename, d.embedding_model)
    if any(fingerprint(c) != fingerprint(current[c.pk]) for c in chunks):
        raise PermissionDenied('Treść lub wersja kontekstu uległa zmianie. Ponów pytanie.')
    return current_user, list(current.values())


def authorize_cloud(user, configured, consent, question, context, selected, sources, acl_at_start):
    """Fail closed: no remote generation based on global RAG_ACL_ALLOW_REMOTE_MODELS."""
    if not selected:
        return Route(reason='Brak źródeł — nie wykonano wywołania generującego.')
    # Still show the department names of authorized selected sources, never of rejected search candidates.
    departments = tuple(sorted({c.document.department.name if c.document.department_id else '(bez działu)'
                                for _, _, c, _ in selected}))
    if consent is not True:
        return Route(reason='Nie zaznaczono zgody na przesłanie tego pytania i kontekstu do OpenAI.', departments=departments)
    current_user, chunks = _fresh_selection(user, selected, sources, acl_at_start)
    if context != render_context(selected):
        raise PermissionDenied('Kontekst zawiera dane spoza sprawdzonych fragmentów.')
    if not current_user.is_staff:
        return Route(reason='Użytkownik nie posiada uprawnienia do profilu chmurowego.', departments=departments)
    if configured.get('provider') != 'openai':
        return Route(reason='Konfiguracja użytkownika nie wskazuje aktywnego OpenAI.', departments=departments)
    local = AIConfiguration.objects.filter(pk=1).first()
    if local and local.owner_id == current_user.pk and local.owner_uses_local:
        return Route(reason='Właściciel konfiguracji wybrał tryb lokalny.', departments=departments)
    profile = SharedCloudAIConfiguration.objects.filter(pk=1, is_active=True, llm_provider='openai', embedding_provider='ollama').first()
    if not profile or not profile.openai_key_ciphertext:
        return Route(reason='Brak aktywnego profilu OpenAI z lokalnymi embeddingami lub klucza API.', departments=departments)
    try:
        model = normalize_model(profile.openai_chat_model)
        extra = safe_openai_extra(profile.openai_extra)
        limit = int(profile.cloud_max_output_tokens)
        if not 1 <= limit <= 32768:
            raise ValueError('limit')
    except (ValueError, TypeError, OverflowError):
        return Route(reason='Niedozwolone parametry profilu OpenAI w RAG. Sprawdź model, limit i JSON parametrów.', departments=departments)
    if configured.get('model') != 'openai:' + profile.openai_chat_model:
        return Route(reason='Konfiguracja modelu zmieniła się od początku zapytania. Ponów pytanie.', departments=departments)
    selected_groups = {c.document.department_id for c in chunks}
    policies = list(DepartmentCloudPolicy.objects.filter(department_id__in=selected_groups,
                 department__name__in=DEPARTMENTS, allow_rag=True).order_by('department_id'))
    if not route_allowed(selected_groups, {p.department_id for p in policies}):
        return Route(reason='Co najmniej jeden dokument należy do działu bez zgody RAG na OpenAI lub nie ma przypisanego działu.', departments=departments)
    if contains_potential_secret(question) or contains_potential_secret(context) or contains_potential_secret(str(extra)):
        return Route(reason='Wykryto potencjalny sekret lub identyfikator w pytaniu, kontekście lub parametrach. Przetwarzanie lokalne.', departments=departments)
    policy_signature = canonical_hash([(p.department_id, p.allow_rag, p.allow_retry, p.updated_at.isoformat()) for p in policies])
    return Route(True, 'Wszystkie wybrane działy zezwalają na RAG w OpenAI; potwierdzono zgodę i ACL.',
                 departments, model, all(p.allow_retry for p in policies), extra, limit,
                 profile.revision, policy_signature, profile.openai_key_ciphertext)


def cache_key(local_key, question, context, route):
    return cloud_cache_key(local_key, question, context, route.model, route.revision,
                           route.extra, route.limit, route.signature())


def cloud_prompts(question, context, *, retry=False):
    system, prompt = ai._prompts(question, context)
    system += '\n' + CLOUD_GUIDANCE
    if retry:
        system += '\n' + RETRY_GUIDANCE
    return system, prompt


def openai_answer(user, configured, route, consent, question, context, selected, sources, acl_at_start, *, retry=False):
    """Single Responses API call; only metadata, never credentials/raw payload in diagnostics."""
    fresh = authorize_cloud(user, configured, consent, question, context, selected, sources, acl_at_start)
    if not fresh.allowed or fresh.signature() != route.signature() or (retry and not fresh.retry):
        raise PermissionDenied('Polityka lub konfiguracja OpenAI uległa zmianie. Nie wysłano kolejnego zapytania.')
    system, prompt = cloud_prompts(question, context, retry=retry)
    # Fixed endpoint and mandatory fields take precedence over validated extras.
    payload = {**fresh.extra, 'model': fresh.model, 'instructions': system, 'input': prompt,
               'max_output_tokens': fresh.limit, 'store': False}
    try:
        key = decrypt_secret(fresh.credential)
    except Exception:
        raise ai.AIProviderError('Nie można odczytać skonfigurowanego klucza OpenAI.') from None
    if not key:
        raise ai.AIProviderError('Brak klucza OpenAI.')
    try:
        response = tracked_post('https://api.openai.com/v1/responses', json=payload,
                                headers={'Authorization': 'Bearer '+key, 'Content-Type': 'application/json'},
                                timeout=180, allow_redirects=False)
    except requests.RequestException:
        raise ai.AIProviderError('Nie udało się połączyć z OpenAI. Nie przełączono na inny model.') from None
    if not 200 <= response.status_code < 300:
        raise ai.AIProviderError(f'OpenAI zwróciło HTTP {response.status_code}. Nie przełączono na inny model.')
    try:
        text, metadata = parse_openai_response(response.json())
    except (ValueError, TypeError):
        raise ai.AIProviderError('OpenAI zwróciło niekompletną lub nieprawidłową odpowiedź tekstową.') from None
    metadata['http_status'] = response.status_code
    request_id = response.headers.get('x-request-id')
    if isinstance(request_id, str):
        metadata['request_id'] = request_id[:200]
    return text, metadata

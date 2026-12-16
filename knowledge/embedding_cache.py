"""Persistent local-only document embedding cache. No raw text is persisted here."""
import logging
from urllib.parse import urlparse
import requests
from django.conf import settings
from django.db import DatabaseError
from . import ai_providers as ai
from .models import EmbeddingCacheEntry
from .embedding_cache_core import fingerprint, resolve, validate

logger = logging.getLogger(__name__)


def local_signature():
    ai._ensure_enabled()
    cfg = ai.current_config()
    if (cfg.embedding_provider if cfg else 'ollama') != 'ollama':
        return None
    model = cfg.ollama_embed_model if cfg else settings.OLLAMA_EMBED_MODEL
    endpoint = (cfg.ollama_url if cfg else settings.OLLAMA_URL).rstrip('/')
    options = cfg.ollama_embed_extra if cfg else {}
    try:
        parsed = urlparse(endpoint)
        if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1')
                or parsed.port != 11434 or parsed.username or parsed.password or parsed.path
                or parsed.query or parsed.fragment):
            return None
        response = requests.get(endpoint + '/api/tags', timeout=5, allow_redirects=False)
        if response.status_code != 200:
            return None
        tags = response.json()
        if not isinstance(tags, dict) or not isinstance(tags.get('models'), list):
            return None
    except (requests.RequestException, ValueError):
        return None
    name = model if ':' in model.rsplit('/', 1)[-1] else model + ':latest'
    digests = {m.get('digest') for m in tags.get('models', [])
               if isinstance(m, dict) and (m.get('name') == name or m.get('model') == name)
               and isinstance(m.get('digest'), str) and m['digest']}
    if len(digests) != 1:
        return None
    return fingerprint({'schema': 1, 'provider': 'ollama', 'endpoint': endpoint,
                        'model': name, 'digest': digests.pop(), 'options': options or {},
                        'epoch': getattr(settings, 'RAG_EMBED_CACHE_EPOCH', '1')})


def document_embeddings(document, texts, generate):
    """Caller has already enforced ACL and model policy. Never caches cloud vectors."""
    texts = list(texts)
    if not texts:
        return []
    def uncached():
        vectors = []
        for i in range(0, len(texts), 8):
            vectors.extend(validate(generate(texts[i:i+8]), len(texts[i:i+8])))
        return validate(vectors, len(texts))
    if not getattr(settings, 'RAG_EMBED_CACHE_ENABLED', True):
        return uncached()
    signature = local_signature()
    if signature is None:
        return uncached()
    scope = ('department:' + str(document.department_id) if document.department_id
             else 'owner:' + str(document.owner_id))
    pending = {}
    def read(keys):
        try:
            result = {}
            for i in range(0, len(keys), 400):
                result.update(EmbeddingCacheEntry.objects.filter(scope=scope, signature=signature,
                              pk__in=keys[i:i+400]).values_list('pk','vector'))
            return result
        except DatabaseError:
            logger.warning('Embedding cache: odczyt niedostępny; generowanie bez cache.')
            return {}
    vectors, stats = resolve(texts, scope, signature, read, pending.update, generate)
    # Check even on all-hit requests, before returning vectors or storing misses.
    if local_signature() != signature:
        raise ai.AIProviderError('Model lub ustawienia embeddingów zmieniły się podczas operacji. Ponów po ustabilizowaniu konfiguracji.')
    if pending:
        try:
            EmbeddingCacheEntry.objects.bulk_create([
                EmbeddingCacheEntry(key=k, scope=scope, signature=signature, vector=v)
                for k,v in pending.items()], update_conflicts=True, update_fields=['vector'], unique_fields=['key'], batch_size=100)
        except DatabaseError:
            logger.warning('Embedding cache: zapis niedostępny; poprawne wektory zachowano w operacji.')
    logger.warning('Embedding cache: trafienia=%s, wygenerowane=%s, unikalne=%s, fragmenty=%s',
                   stats['hits'], stats['generated'], stats['unique'], len(texts))
    return vectors

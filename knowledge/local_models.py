"""Read the local model inventory without sending any user data."""

import requests
from django.conf import settings

from .ai_providers import current_config, is_local_ollama, local_test_scope


def model_inventory():
    with local_test_scope():
        cfg = current_config()
    base = (cfg.ollama_url if cfg else settings.OLLAMA_URL).rstrip("/")
    embed = cfg.ollama_embed_model if cfg else settings.OLLAMA_EMBED_MODEL
    chat = cfg.ollama_chat_model if cfg else settings.OLLAMA_CHAT_MODEL
    result = {"connection": False, "embed": False, "chat": False, "embed_name": embed, "chat_name": chat}
    if cfg and not cfg.is_active:
        return {**result, "reason": "Administrator wyłączył lokalne modele."}
    try:
        if not is_local_ollama(base):
            return {**result, "reason": "Sprawdź adres lokalnej Ollamy w konfiguracji."}
        response = requests.get(base + "/api/tags", timeout=(0.6, 1.5), allow_redirects=False)
        if response.status_code != 200:
            return {**result, "reason": "Ollama nie zwróciła listy modeli."}
        models = response.json()["models"]
        if not isinstance(models, list):
            raise ValueError
        names = {m.get("name") or m.get("model") for m in models if isinstance(m, dict)}
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return {**result, "reason": "Nie udało się połączyć z Ollamą. Sprawdź, czy działa."}

    def installed(model):
        return bool(model and (model in names or model + ":latest" in names))

    return {**result, "connection": True, "embed": installed(embed), "chat": installed(chat)}

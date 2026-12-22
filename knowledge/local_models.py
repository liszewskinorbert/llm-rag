"""Read the local model inventory without sending any user data."""

import requests
from django.conf import settings

from . import radeon
from .ai_providers import current_config, is_local_ollama, local_test_scope


def _models(base, endpoint):
    if not is_local_ollama(base):
        return None
    try:
        response = requests.get(base + endpoint, timeout=(0.6, 1.5), allow_redirects=False)
        if response.status_code == 200:
            models = response.json()["models"]
            if isinstance(models, list):
                return [item for item in models if isinstance(item, dict)]
    except (requests.RequestException, ValueError, TypeError, KeyError):
        pass
    return None


def _matches(item, model):
    return bool(model and (item.get("name") or item.get("model")) in (model, model + ":latest"))


def placements(base, **names):
    """Report only the configured models. A request to offload layers is not proof of GPU use."""
    models = _models(base, "/api/ps")
    result = {}
    for key, name in names.items():
        if models is None:
            result[key] = "brak danych o pamięci"
            continue
        model = next((item for item in models if _matches(item, name)), None)
        if not model:
            result[key] = "model poza pamięcią"
            continue
        vram = model.get("size_vram")
        if type(vram) is not int or vram < 0:
            result[key] = "brak danych o pamięci"
        elif not vram:
            result[key] = "CPU · 0 MiB VRAM"
        else:
            result[key] = f"GPU · {max(1, round(vram / 1024**2))} MiB VRAM"
    return result


def model_inventory(*, include_compute=False):
    with local_test_scope():
        cfg = current_config()
    base = (cfg.ollama_url if cfg else settings.OLLAMA_URL).rstrip("/")
    embed = cfg.ollama_embed_model if cfg else settings.OLLAMA_EMBED_MODEL
    chat = cfg.ollama_chat_model if cfg else settings.OLLAMA_CHAT_MODEL
    result = {"connection": False, "embed": False, "chat": False, "embed_name": embed, "chat_name": chat}
    if include_compute and radeon.enabled():
        result["opencl"] = radeon.opencl_status()
    if cfg and not cfg.is_active:
        return {**result, "reason": "Administrator wyłączył lokalne modele."}
    if not is_local_ollama(base):
        return {**result, "reason": "Sprawdź adres lokalnej Ollamy w konfiguracji."}
    models = _models(base, "/api/tags")
    if models is None:
        return {**result, "reason": "Nie udało się połączyć z Ollamą. Sprawdź, czy działa."}
    if "opencl" in result:
        result["memory"] = placements(base, embed=embed, chat=chat)
    return {
        **result,
        "connection": True,
        "embed": any(_matches(item, embed) for item in models),
        "chat": any(_matches(item, chat) for item in models),
    }

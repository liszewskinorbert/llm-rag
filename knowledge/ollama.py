"""Zgodność wsteczna: wszystkie wywołania przechodzą przez konfigurację Django Admin.
Nie utrzymujemy drugiej, niezależnej konfiguracji parametrów na stałe.
"""
from .ai_providers import answer, embeddings, AIProviderError

OllamaError = AIProviderError

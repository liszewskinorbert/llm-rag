"""Local installation defaults. Keep application data and secrets outside served paths."""

import os
import secrets
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured


def django_secret(data_dir):
    configured = os.environ.get("DJANGO_SECRET_KEY", "").strip()
    if configured:
        return configured
    # Fresh installations need one stable key across restarts and worker processes.
    folder = Path(data_dir) / "secret"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "django.key"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w", encoding="ascii") as output:
            output.write(secrets.token_urlsafe(64))
    value = path.read_text(encoding="ascii").strip()
    if len(value) < 50:
        raise ImproperlyConfigured("Nieprawidłowy plik secret/django.key. Przywróć klucz z kopii zapasowej.")
    return value


def database(data_dir):
    engine = os.getenv("RAG_DB_ENGINE", "sqlite").strip().lower()
    if engine == "sqlite":
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": Path(data_dir) / "db.sqlite3",
            "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
        }
    if engine != "postgresql":
        raise ImproperlyConfigured("RAG_DB_ENGINE wymaga wartości sqlite lub postgresql.")
    if not os.getenv("POSTGRES_PASSWORD"):
        raise ImproperlyConfigured("Ustaw POSTGRES_PASSWORD dla PostgreSQL.")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "llm_rag"),
        "USER": os.getenv("POSTGRES_USER", "llm_rag"),
        "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "OPTIONS": {"connect_timeout": 10, "sslmode": os.getenv("PGSSLMODE", "prefer")},
    }

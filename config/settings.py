# cpu_rag department ACL v1
import os
from pathlib import Path
from dotenv import load_dotenv
from .runtime import database, django_secret
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')
DATA_DIR = Path(os.getenv("RAG_DATA_DIR") or BASE_DIR).expanduser().resolve()
SECRET_KEY = django_secret(DATA_DIR)
RAG_USAGE_DB_PATH = DATA_DIR / "rag_usage_private.sqlite3"
if DATA_DIR != BASE_DIR:
    AI_SECRET_KEY_FILE = DATA_DIR / "secret" / "credential.key"
DEBUG = os.getenv('DJANGO_DEBUG', '0') == '1'
ALLOWED_HOSTS = [h.strip() for h in os.getenv('DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost').split(',') if h.strip()]
INSTALLED_APPS = ['knowledge.department_admin.DepartmentAdminConfig', 'django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles', 'knowledge']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware', 'django.middleware.common.CommonMiddleware', 'django.middleware.csrf.CsrfViewMiddleware', 'django.contrib.auth.middleware.AuthenticationMiddleware', 'django.contrib.messages.middleware.MessageMiddleware', 'django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [], 'APP_DIRS': True, 'OPTIONS': {'context_processors': ['django.template.context_processors.debug', 'django.template.context_processors.request', 'django.contrib.auth.context_processors.auth', 'django.contrib.messages.context_processors.messages']}}]
WSGI_APPLICATION = 'config.wsgi.application'
DATABASES = {'default': database(DATA_DIR)}
AUTH_PASSWORD_VALIDATORS = [{'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'}, {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'}, {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'}, {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'}]
LANGUAGE_CODE = 'pl'
TIME_ZONE = 'Europe/Warsaw'
USE_I18N = True
USE_TZ = True
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / '.staticfiles'
if STATIC_ROOT.is_dir() and not DEBUG:
    MIDDLEWARE.insert(1, 'whitenoise.middleware.WhiteNoiseMiddleware')
MEDIA_ROOT = DATA_DIR / 'media'
MEDIA_URL = 'media/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/accounts/login/'
OLLAMA_URL = os.getenv('OLLAMA_URL', 'http://127.0.0.1:11434').rstrip('/')
OLLAMA_CHAT_MODEL = os.getenv('OLLAMA_CHAT_MODEL', 'qwen2.5:1.5b')
OLLAMA_EMBED_MODEL = os.getenv('OLLAMA_EMBED_MODEL', 'qwen3-embedding:0.6b')
RAG_TOP_K = max(1, min(10, int(os.getenv('RAG_TOP_K', '5'))))
RAG_MIN_SIMILARITY = float(os.getenv('RAG_MIN_SIMILARITY', '0.35'))
MAX_UPLOAD_MB = int(os.getenv('MAX_UPLOAD_MB', '10'))

# Katalog nadrzędny do synchronizacji (pusty = wyłączona synchronizacja).
RAG_SYNC_ROOT = os.getenv('RAG_SYNC_ROOT', '').strip()

# W v4 rozmiary chunków są wyrażone w ZNAKACH (nie tokenach).
RAG_CHUNK_SIZE = max(250, min(5000, int(os.getenv('RAG_CHUNK_SIZE', '1100'))))
RAG_CHUNK_OVERLAP = max(0, min(RAG_CHUNK_SIZE - 1, int(os.getenv('RAG_CHUNK_OVERLAP', '130'))))

# cpu_rag: menu i sterowanie diagnostyką
INSTALLED_APPS = [*INSTALLED_APPS, 'site_controls.apps.SiteControlsConfig']
MIDDLEWARE = [*MIDDLEWARE, 'site_controls.visibility.QualityGate']
for _rag_template_engine in TEMPLATES:
    if _rag_template_engine['BACKEND'] == 'django.template.backends.django.DjangoTemplates':
        _rag_options = _rag_template_engine.setdefault('OPTIONS', {})
        _rag_options['context_processors'] = [
            *_rag_options.get('context_processors', ()), 'site_controls.visibility.display_context'
        ]

INSTALLED_APPS = [*INSTALLED_APPS, 'rag_accounts']

# cpu_rag: konfiguracja resetu hasła
import os as _rag_os
RAG_RESET_MODE = _rag_os.getenv("RAG_RESET_MODE", "off").strip().lower()
RAG_PUBLIC_URL = _rag_os.getenv("RAG_PUBLIC_URL", "").strip()
PASSWORD_RESET_TIMEOUT = int(_rag_os.getenv("RAG_RESET_TIMEOUT", "3600"))
if RAG_RESET_MODE == "console":
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
elif RAG_RESET_MODE == "smtp":
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = _rag_os.getenv("RAG_SMTP_HOST", globals().get("EMAIL_HOST", ""))
    EMAIL_PORT = int(_rag_os.getenv("RAG_SMTP_PORT", globals().get("EMAIL_PORT", 587)))
    EMAIL_HOST_USER = _rag_os.getenv("RAG_SMTP_USER", globals().get("EMAIL_HOST_USER", ""))
    EMAIL_HOST_PASSWORD = _rag_os.getenv("RAG_SMTP_PASSWORD", globals().get("EMAIL_HOST_PASSWORD", ""))
    EMAIL_USE_SSL = _rag_os.getenv("RAG_SMTP_SSL", "0") == "1"
    EMAIL_USE_TLS = _rag_os.getenv("RAG_SMTP_TLS", "0" if EMAIL_USE_SSL else "1") == "1"
    EMAIL_TIMEOUT = 10
    DEFAULT_FROM_EMAIL = _rag_os.getenv("RAG_SMTP_FROM", globals().get("DEFAULT_FROM_EMAIL", ""))

# cpu_rag: nadrzędne szablony administracji i stron błędów
from pathlib import Path as _RagThemePath
_rag_theme_dir = _RagThemePath(BASE_DIR) / "templates"
for _rag_theme_engine in TEMPLATES:
    if _rag_theme_engine.get("BACKEND") == "django.template.backends.django.DjangoTemplates":
        _rag_dirs = _rag_theme_engine.get("DIRS", ())
        _rag_theme_engine["DIRS"] = [_rag_theme_dir, *(
            p for p in _rag_dirs if _RagThemePath(p) != _rag_theme_dir
        )]

# Default group data to Ollama on loopback.
from os import getenv as _acl_getenv
RAG_ACL_ALLOW_REMOTE_MODELS = _acl_getenv('RAG_ACL_ALLOW_REMOTE_MODELS', '0') == '1'

# Explicit cloud consent policy for knowledge quality review; off by default.
KQG_CLOUD_DEPARTMENTS = tuple(x.strip() for x in os.getenv("KQG_CLOUD_DEPARTMENTS", "").split(",") if x.strip())

# Local validation is available by default on a local-only installation.
KQG_LOCAL_REVIEW = os.getenv('KQG_LOCAL_REVIEW', '1' if not KQG_CLOUD_DEPARTMENTS else '0') == '1'
RAG_PDF_OCR = os.getenv('RAG_PDF_OCR', '0') == '1'
RAG_OCR_LANG = os.getenv('RAG_OCR_LANG', 'pol')

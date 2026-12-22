"""Department access control. Django staff is not a data administrator."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.db.models import Q

DEPARTMENTS = {"IT": "it", "Marketing": "marketing", "Kadry": "kadry",
               "Sprzedaż": "sprzedaz", "Zarząd": "zarzad"}


def department_groups(user):
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return Group.objects.none()
    if user.is_superuser:
        return Group.objects.filter(name__in=DEPARTMENTS).order_by("name")
    return user.groups.filter(name__in=DEPARTMENTS).order_by("name")


def global_read(user):
    return bool(getattr(user, "is_authenticated", False) and user.is_active and (
        user.is_superuser or user.groups.filter(name="Zarząd").exists()
    ))


def department_filter(user, prefix=""):
    groups = department_groups(user)
    if global_read(user):
        return Q(**{prefix + "pk__isnull": False})
    return Q(**{prefix + "department__in": groups})


def is_admin(user):
    return bool(getattr(user, "is_authenticated", False) and user.is_active and user.is_superuser)


def require_admin(user):
    if not is_admin(user):
        raise PermissionDenied("Tylko administrator może zarządzać katalogami działów.")


def choose_department(user, submitted):
    groups = department_groups(user)
    if not submitted:
        first = list(groups[:2])
        return first[0] if len(first) == 1 else None
    if not submitted.isascii() or not submitted.isdecimal() or len(submitted) > 10:
        return None
    return groups.filter(pk=int(submitted)).first()


def scope_token(user):
    pairs = list(department_groups(user).order_by("pk").values_list("pk", "name"))
    return sha256(repr(("acl1", global_read(user), pairs)).encode("utf-8")).hexdigest()


def source_ids(sources):
    if not isinstance(sources, list):
        return None
    result = set()
    for source in sources:
        if not isinstance(source, dict) or type(source.get("document_id")) is not int or source["document_id"] <= 0:
            return None
        result.add(source["document_id"])
    return result


def sources_allowed(user, sources):
    ids = source_ids(sources)
    if ids is None:
        return False
    if not ids:
        return True
    from .models import Document
    return Document.objects.filter(department_filter(user), pk__in=ids).count() == len(ids)


def visible_logs(user, logs):
    from .models import Document
    token = scope_token(user)
    ids = set(Document.objects.filter(department_filter(user)).values_list("pk", flat=True))
    for entry in logs.filter(acl_scope=token).iterator():
        referenced = source_ids(entry.sources)
        if entry.target_document_id is not None and entry.target_document_id not in ids:
            continue
        if referenced is not None and referenced <= ids:
            yield entry


@contextmanager
def data_model_scope(user):
    from .ai_providers import ai_scope, local_test_scope
    with ai_scope(user):
        if getattr(settings, "RAG_ACL_ALLOW_REMOTE_MODELS", False):
            yield
        else:
            with local_test_scope():
                yield


def allow_model_data(provider):
    # The configured Ollama address must also be on loopback by default.
    if getattr(settings, "RAG_ACL_ALLOW_REMOTE_MODELS", False):
        return
    if provider != "ollama":
        raise PermissionDenied("Dane działów wymagają lokalnej Ollamy. Zdalne modele są zablokowane.")
    from urllib.parse import urlsplit
    from .ai_providers import current_config
    config = current_config()
    url = urlsplit(getattr(config, "ollama_url", None) or settings.OLLAMA_URL)
    if url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise PermissionDenied("Dane działów wymagają Ollamy na lokalnym adresie.")


def grouped_upload_to(instance, filename):
    stamp = timezone.now().strftime("%Y/%m/%d")
    # Use immutable DB IDs, not user-supplied group names.
    bucket = str(instance.department_id) if instance.department_id else "unassigned"
    return f"documents/groups/{bucket}/{stamp}/{Path(filename).name}"


def department_root(group):
    if group is None or group.name not in DEPARTMENTS:
        raise ValueError("Katalog nie jest przypisany do obsługiwanego działu.")
    if not settings.RAG_SYNC_ROOT:
        raise ValueError("Brak RAG_SYNC_ROOT w konfiguracji.")
    base = Path(settings.RAG_SYNC_ROOT).expanduser().resolve(strict=True)
    for setting in ("MEDIA_ROOT", "STATIC_ROOT"):
        path = getattr(settings, setting, None)
        if path:
            public = Path(path).expanduser().resolve()
            if base.is_relative_to(public) or public.is_relative_to(base):
                raise ValueError("Katalog synchronizacji musi być oddzielony od MEDIA_ROOT i STATIC_ROOT.")
    raw = base / DEPARTMENTS[group.name]
    resolved = raw.resolve(strict=True)
    if raw.is_symlink() or resolved != raw or not resolved.is_dir():
        raise ValueError("Katalog działu musi być osobnym katalogiem, bez dowiązania.")
    return resolved

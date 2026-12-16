from unicodedata import normalize
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.views import PasswordResetView
from django.core.cache import cache
from django.http import HttpResponseRedirect
from django.utils.crypto import salted_hmac


def recovery_origin():
    """Only operator-configured origins; never use the request Host for links."""
    mode = settings.RAG_RESET_MODE
    raw = settings.RAG_PUBLIC_URL
    if mode not in {"console", "smtp"} or not raw or any(c.isspace() for c in raw):
        return None
    try:
        url = urlsplit(raw)
        url.port
        hostname = url.hostname
    except ValueError:
        return None
    if not hostname or url.username is not None or url.password is not None or url.path not in ("", "/") or url.query or url.fragment:
        return None
    if mode == "console":
        if (settings.DEBUG and url.scheme in {"http", "https"} and hostname in {"localhost", "127.0.0.1", "::1"}
                and settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend"):
            return url
    elif (settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend" and url.scheme == "https"
            and bool(settings.EMAIL_HOST) and (bool(settings.EMAIL_USE_TLS) != bool(settings.EMAIL_USE_SSL))):
        return url
    return None


def limited(kind, value, limit, seconds):
    digest = salted_hmac("cpu_rag.password_reset." + kind, value, algorithm="sha256").hexdigest()
    key = f"cpu_rag:password_reset:{kind}:{digest}"
    if cache.add(key, 1, timeout=seconds):
        return False
    try:
        return cache.incr(key) > limit
    except ValueError:  # Entry expired between the two operations.
        return not cache.add(key, 1, timeout=seconds)


class UniqueAccountResetForm(PasswordResetForm):
    def get_users(self, email):
        candidates = super().get_users(email)
        user = next(candidates, None)
        if user is not None and next(candidates, None) is None:
            yield user


class RecoveryRequest(PasswordResetView):
    form_class = UniqueAccountResetForm
    template_name = "rag_accounts/request.html"
    email_template_name = "rag_accounts/email.txt"
    subject_template_name = "rag_accounts/subject.txt"

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "recovery_ready": bool(recovery_origin())}

    def form_valid(self, form):
        origin = recovery_origin()
        if origin is not None:
            email = form.cleaned_data["email"].strip()
            address = self.request.META.get("REMOTE_ADDR") or "unknown"
            if not limited("ip", address, 12, 900) and not limited("email", normalize("NFKC", email).casefold(), 3, 900):
                form.save(domain_override=origin.netloc, use_https=origin.scheme == "https",
                          request=self.request, email_template_name=self.email_template_name,
                          subject_template_name=self.subject_template_name,
                          from_email=settings.DEFAULT_FROM_EMAIL,
                          token_generator=self.token_generator)
        return HttpResponseRedirect(self.get_success_url())

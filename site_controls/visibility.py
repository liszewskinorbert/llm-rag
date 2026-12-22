# cpu_rag department ACL v1
from django.http import Http404
from .models import SiteDisplay


def get_display(request):
    if hasattr(request, "_rag_site_display"):
        return request._rag_site_display
    user = request.user
    result = {}
    if user.is_authenticated:
        state = SiteDisplay.objects.filter(pk=1).first()
        if state is not None:
            staff = user.is_staff
            result = {
                name: (staff or not state.staff_only) and getattr(state, name)
                for name in ("overview", "timings", "answer_quality", "usage", "stats")
            }
            result["quality_lab"] = user.is_superuser and state.quality_lab
    request._rag_site_display = result
    return result


def display_context(request):
    match = request.resolver_match
    route = match.url_name if match else ""
    if route in {"review_document", "document_text", "documents_check", "document_edit", "documents_upload", "upload"}:
        route = "documents"
    if route not in {"home", "statistics", "history", "quality_dashboard", "documents"}:
        return {}
    return {"rag_site": get_display(request), "rag_site_route": route}


class QualityGate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        match = request.resolver_match
        if match and match.url_name in {"quality_dashboard", "quality_add_case"}:
            if not get_display(request).get("quality_lab"):
                raise Http404

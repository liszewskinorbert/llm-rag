"""Explicit, non-destructive replacement of the author's previous local upload."""

from difflib import SequenceMatcher

from django.core import signing
from django.core.exceptions import ValidationError

from .conflict_resolution import fingerprint
from .knowledge_review import digest
from .models import Document
from .tabular import ImportProblem

SALT = "knowledge.replace-upload.v1"


def _same_name(doc):
    return Document.objects.filter(
        department_id=doc.department_id, filename=doc.filename, status="ready"
    ).exclude(pk=doc.pk)


def _changes(old, new):
    # Bound SequenceMatcher's work and the amount of old material rendered per upload.
    if not old or len(old) + len(new) > 80_000 or old.count("\n") + new.count("\n") > 1200:
        return None
    before, after = old.splitlines(), new.splitlines()
    changes = []
    for op, i, j, k, end in SequenceMatcher(None, before, after).get_opcodes():
        if op == "equal":
            continue
        if j - i + end - k + len(changes) > 40:
            return None
        changes.extend(("removed", pos + 1, before[pos]) for pos in range(i, j))
        changes.extend(("added", pos + 1, after[pos]) for pos in range(k, end))
    return changes


def replacement_option(doc, user, version, text):
    """The original must be identifiable without guessing which file the author meant."""
    matches = list(_same_name(doc).order_by("pk")[:2])
    if not matches:
        return {}
    old = matches[0]
    if (
        len(matches) != 1
        or old.owner_id != user.pk
        or doc.owner_id != user.pk
        or doc.source_folder_id
        or old.source_folder_id
        or doc.index_revision
    ):
        return {"same_name": True}
    payload = {
        "document": doc.pk,
        "preview": digest(str(version)),
        "previous": old.pk,
        "fingerprint": fingerprint(old),
    }
    return {
        "same_name": True,
        "previous": old,
        "replacement_token": signing.dumps(payload, salt=SALT),
        "changes": _changes(old.normalized_text, text),
    }


def read_replacements(tokens, prepared):
    if len(tokens) > len(prepared):
        raise ImportProblem("Wybierz dokumenty, które mają zastąpić wcześniejsze wersje.")
    replacements = {}
    seen = set()
    for token in tokens:
        try:
            choice = signing.loads(token, salt=SALT, max_age=3600)
        except signing.BadSignature:
            raise ImportProblem("Wybór poprzedniej wersji wygasł. Sprawdź dokumenty ponownie.") from None
        pk = choice["document"]
        if (
            pk not in prepared
            or choice["preview"] != digest(str(prepared[pk]["version"]))
            or pk in replacements
            or choice["previous"] in seen
        ):
            raise ImportProblem("Wybierz jedną nową wersję dla każdego zastępowanego dokumentu.")
        seen.add(choice["previous"])
        replacements[pk] = {"pk": choice["previous"], "fingerprint": choice["fingerprint"]}
    return replacements


def previous_upload(doc, author_id, choice, *, lock=False):
    versions = _same_name(doc)
    if lock:
        versions = versions.select_for_update()
    matches = list(versions.order_by("pk")[:2])
    if (
        doc.index_revision
        or doc.source_folder_id
        or doc.owner_id != author_id
        or len(matches) != 1
        or matches[0].pk != choice["pk"]
        or matches[0].owner_id != author_id
        or matches[0].source_folder_id
        or fingerprint(matches[0]) != choice["fingerprint"]
    ):
        raise ValidationError("Poprzednia wersja zmieniła się. Sprawdź pliki ponownie.")
    return matches[0]


def retire_previous_upload(doc, review):
    """Must run in the same transaction that publishes the first successful index."""
    choice = review.report.get("replaces")
    if choice and doc.index_revision == 0:
        old = previous_upload(doc, review.report["approved_by"], choice, lock=True)
        old.status = "superseded"
        old.error = f"Zastąpiono dokumentem #{doc.pk}"
        old.save(update_fields=["status", "error"])

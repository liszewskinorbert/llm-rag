"""One permission scope shared by the UI and the worker."""
from datetime import timedelta
from django.utils import timezone
from .department_acl import department_groups, is_admin
from .models import Document, IndexingJob, KnowledgeReviewConfiguration

ACTIVE = ('queued', 'running')


def configuration():
    cfg = KnowledgeReviewConfiguration.objects.filter(pk=1).first()
    return (cfg.indexing_mode, cfg.indexing_batch_size) if cfg else ('manual', 10)


def eligible_documents(user):
    docs = Document.objects.filter(department__in=department_groups(user))
    if not is_admin(user):
        docs = docs.filter(owner=user)
    return docs


def expire_queued(user):
    return IndexingJob.objects.filter(owner=user, status='queued',
        created_at__lt=timezone.now()-timedelta(minutes=2)).update(
        status='failed', finished_at=timezone.now(), output='Proces nie wystartował w ciągu 2 minut.')


def active_job(user):
    return IndexingJob.objects.filter(owner=user, status__in=ACTIVE).order_by('-created_at', '-pk').first()


def old_running(job):
    # A long run is not proof of a dead worker. Never steal processing documents.
    return bool(job and job.status == 'running' and job.started_at and
                job.started_at < timezone.now()-timedelta(minutes=30))

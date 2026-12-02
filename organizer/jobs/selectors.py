"""Read queries for job postings."""

from django.db.models import Q, QuerySet

from .models import JobPosting


def find_duplicates(posting: JobPosting) -> QuerySet[JobPosting]:
    """Other postings that look like the same job ad, newest first.

    A match on any one signal counts: the same canonical link, the same fingerprint
    (company + title + city), or the same job id from the same source. The app only
    WARNS about these (ADR 0008): a re-posted job or two openings with the same title
    are real cases, so nothing is merged automatically.

    Uses the stored signals. For a posting that isn't saved yet (or was changed since),
    call posting.refresh_identity() first.
    """
    matches = Q()
    if posting.canonical_url:
        matches |= Q(canonical_url=posting.canonical_url)
    if posting.fingerprint:
        matches |= Q(fingerprint=posting.fingerprint)
    if posting.external_id:
        matches |= Q(source_id=posting.source_id, external_id=posting.external_id)
    if not matches:  # an empty Q() is False: no signal, so nothing to compare
        return JobPosting.objects.none()
    return (
        JobPosting.objects.filter(matches)
        .exclude(pk=posting.pk)  # not itself (exclude(pk=None) on a new posting: no-op)
        # application__stage: a reverse one-to-one can be JOINed too, so the page can
        # say "you applied, stage Rejected" without one query per row.
        .select_related("company", "source", "application__stage")
    )

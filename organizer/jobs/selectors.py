"""Read queries for job postings."""

from django.db.models import Count, Exists, OuterRef, Q, QuerySet

from .models import JobPosting, TriageStatus

# The inbox tabs, in order. "Applied" postings live on the applications pages instead.
INBOX_STATUSES = (TriageStatus.NEW, TriageStatus.SAVED, TriageStatus.IGNORED)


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


def inbox_postings(
    status: str = TriageStatus.NEW, search: str = "", source_id: int | None = None
) -> QuerySet[JobPosting]:
    """The postings of one inbox tab, newest first, each with has_duplicate (True/False).

    has_duplicate is worked out by the database for all rows in the same query: Exists()
    runs a small sub-query per row, and OuterRef("...") means "the value of the row
    outside", like find_duplicates() but for every posting at once.
    """
    same_job = JobPosting.objects.filter(
        (Q(canonical_url=OuterRef("canonical_url")) & ~Q(canonical_url=""))
        | (Q(fingerprint=OuterRef("fingerprint")) & ~Q(fingerprint=""))
        | (
            Q(source_id=OuterRef("source_id"), external_id=OuterRef("external_id"))
            & ~Q(external_id="")
        )
    ).exclude(pk=OuterRef("pk"))
    postings = (
        JobPosting.objects.filter(triage_status=status)
        .select_related("company", "source")
        .annotate(has_duplicate=Exists(same_job))
    )
    if search := search.strip():
        postings = postings.filter(
            Q(title__icontains=search)
            | Q(company__name__icontains=search)
            | Q(company_name_raw__icontains=search)
            | Q(city__icontains=search)
        )
    if source_id:
        postings = postings.filter(source_id=source_id)
    return postings  # ordering: Meta.ordering, newest found first


def inbox_counts() -> dict[str, int]:
    """How many postings each inbox tab has: {"new": 3, "saved": 1, "ignored": 0}.

    One query: Count(..., filter=Q(...)) counts only the matching rows, so all three
    numbers come back together (aggregate() returns a dict).
    """
    return JobPosting.objects.aggregate(
        **{status: Count("pk", filter=Q(triage_status=status)) for status in INBOX_STATUSES}
    )

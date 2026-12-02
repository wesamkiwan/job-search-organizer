"""Write operations for job postings: the rules live here, not in the views."""

from .models import JobPosting, TriageStatus

# What you can set by hand. "Applied" is set by the applications app when an application
# is created (and its stage decides between "saved" and "applied" afterwards).
MANUAL_STATUSES = (TriageStatus.NEW, TriageStatus.SAVED, TriageStatus.IGNORED)


class TriageError(Exception):
    """A triage change that isn't allowed; the message is shown to the user."""


def triage(posting: JobPosting, status: str) -> str:
    """Set the posting's triage status. Returns the status it had before (for "Undo")."""
    if status not in MANUAL_STATUSES:
        raise TriageError("“Applied” is set by adding an application.")
    # application__isnull=False: "has an application". A query instead of
    # posting.application, so the jobs app doesn't need to know the Application model.
    if JobPosting.objects.filter(pk=posting.pk, application__isnull=False).exists():
        raise TriageError("This posting has an application: its stage decides the status.")
    previous = posting.triage_status
    if status != previous:
        posting.triage_status = status
        # update_fields: only these columns (save() then skips the duplicate signals).
        posting.save(update_fields=("triage_status", "updated_at"))
    return previous

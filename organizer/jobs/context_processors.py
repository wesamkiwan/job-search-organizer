"""Context processors of the jobs app (available in every template)."""

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from .models import JobPosting, TriageStatus


def inbox(request: HttpRequest) -> dict[str, Any]:
    """{{ inbox_new_count }}: the number of new postings, for the sidebar's Inbox item.

    Lazy, like user_settings: the database is only asked on pages that show it.
    """
    return {
        "inbox_new_count": SimpleLazyObject(
            lambda: JobPosting.objects.filter(triage_status=TriageStatus.NEW).count()
        )
    }

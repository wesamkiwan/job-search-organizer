"""Context processors of the applications app (available in every template)."""

from typing import Any

from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from .tasks import due_count


def tasks(request: HttpRequest) -> dict[str, Any]:
    """{{ tasks_due_count }}: tasks and follow-ups due, for the sidebar's Tasks item.

    Lazy: the database is only asked on pages that show it.
    """
    return {"tasks_due_count": SimpleLazyObject(due_count)}

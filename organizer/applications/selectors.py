"""Read queries for applications (the counterpart of services.py, which writes).

Views, the dashboard and exports reuse these, so "which applications match?" is answered
the same way everywhere, and the queries are tuned in one place (no N+1).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.db.models import OrderBy, Prefetch, Q, QuerySet
from django.utils import timezone

from organizer.companies.models import Company
from organizer.jobs.models import JobPosting, RemoteType, Tag

from .columns import available_columns, sort_expression
from .custom_filters import CustomFilter
from .models import Application, PipelineStage, Priority


class Status:
    """Which applications to show, by their state (the filter above the list)."""

    OPEN = "open"
    CLOSED = "closed"
    ARCHIVED = "archived"
    ALL = "all"

    CHOICES = (
        (OPEN, "Open"),
        (CLOSED, "Closed"),
        (ARCHIVED, "Archived"),
        (ALL, "All"),
    )


# The sort keys are the column keys (columns.py): a whitelist, so a sort value from the
# URL is never passed to order_by() directly. "-" in front means descending.
DEFAULT_SORT = "-updated"


@dataclass(frozen=True)
class ApplicationFilters:
    """Everything the list can be filtered and sorted by. All optional."""

    search: str = ""
    stage: PipelineStage | None = None
    status: str = Status.OPEN
    priority: str = ""
    city: str = ""
    remote_type: str = ""
    sort: str = DEFAULT_SORT
    # "More filters": the custom field filters and their cleaned form values by name.
    custom_filters: tuple[CustomFilter, ...] = ()
    custom_values: dict[str, Any] = field(default_factory=dict)


def application_list(filters: ApplicationFilters | None = None) -> QuerySet[Application]:
    """Applications matching the filters, with everything a list row shows preloaded."""
    filters = filters or ApplicationFilters()

    applications = Application.objects.select_related(
        # One JOIN query instead of one extra query per row for each of these.
        "posting__company",
        "posting__source",
        "stage",
    ).prefetch_related(
        # Tags are many-to-many: a 2nd query loads the tags of ALL rows at once.
        Prefetch("tags", queryset=Tag.objects.order_by("name"))
    )

    if filters.search:
        term = filters.search.strip()
        applications = applications.filter(
            Q(posting__title__icontains=term)
            | Q(posting__company__name__icontains=term)
            | Q(posting__company_name_raw__icontains=term)
            | Q(posting__city__icontains=term)
            | Q(notes__icontains=term)
        )
    if filters.stage is not None:
        applications = applications.filter(stage=filters.stage)
    if filters.priority in Priority.values:
        applications = applications.filter(priority=filters.priority)
    if filters.city:
        # iexact: "berlin" matches "Berlin" (exact match, ignoring upper/lower case).
        applications = applications.filter(posting__city__iexact=filters.city)
    if filters.remote_type in RemoteType.values:
        applications = applications.filter(posting__remote_type=filters.remote_type)
    for custom_filter in filters.custom_filters:
        applications = custom_filter.apply(applications, filters.custom_values)
    applications = _filter_status(applications, filters.status)

    return applications.order_by(*_ordering(filters.sort))


def application_cities() -> list[str]:
    """The cities of postings that have an application, A to Z (for the Location filter).

    distinct(): every city once. The list grows by itself when you apply in a new city.
    """
    cities = (
        JobPosting.objects.filter(application__isnull=False)
        .exclude(city="")
        .order_by("city")
        .values_list("city", flat=True)  # just the values, not whole objects
        .distinct()
    )
    return list(cities)


def applications_for_company(company: Company) -> QuerySet[Application]:
    """A company's applications, newest activity first, with what a row shows."""
    return (
        Application.objects.filter(posting__company=company)
        .select_related("posting", "stage")
        .order_by("-updated_at", "-pk")
    )


# --- Kanban board ------------------------------------------------------------------------

# Closed applications stay on the board for this many days, then only the list shows them.
BOARD_CLOSED_DAYS = 30


@dataclass
class BoardColumn:
    stage: PipelineStage
    applications: list[Application] = field(default_factory=list)


def board_columns(closed_within_days: int = BOARD_CLOSED_DAYS) -> list[BoardColumn]:
    """One column per stage (in stage order), each with its applications.

    Two queries in total, however many stages and cards: all stages, and all cards
    (grouped by stage in Python), instead of one query per column.
    """
    recently = timezone.now() - timedelta(days=closed_within_days)
    applications = (
        Application.objects.filter(is_archived=False)
        .filter(Q(closed_at__isnull=True) | Q(closed_at__gte=recently))
        .select_related("posting__company")
        .order_by("-updated_at", "-pk")  # most recently active first
    )
    # defaultdict(list): a dict that creates an empty list for a key it hasn't seen yet.
    by_stage: defaultdict[int, list[Application]] = defaultdict(list)
    for application in applications:
        by_stage[application.stage_id].append(application)
    return [BoardColumn(stage, by_stage[stage.pk]) for stage in PipelineStage.objects.all()]


def _filter_status(applications: QuerySet[Application], status: str) -> QuerySet[Application]:
    if status == Status.ALL:
        return applications
    if status == Status.ARCHIVED:
        return applications.filter(is_archived=True)
    applications = applications.filter(is_archived=False)
    if status == Status.CLOSED:
        return applications.filter(closed_at__isnull=False)
    return applications.filter(closed_at__isnull=True)  # OPEN, and anything unknown


def _ordering(sort: str) -> tuple[OrderBy, str]:
    """Sort key → ORDER BY. A leading "-" means descending. Empty values always come last."""
    descending = sort.startswith("-")
    expression = sort_expression(sort.removeprefix("-"), available_columns().values())
    if expression is None:  # unknown or unsortable value from the URL: use the default
        return _ordering(DEFAULT_SORT)
    order = expression.desc(nulls_last=True) if descending else expression.asc(nulls_last=True)
    # "-pk" as a tie-breaker: rows with equal values keep a stable order between pages.
    return order, "-pk"

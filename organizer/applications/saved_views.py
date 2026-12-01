"""Saved views of the application list: save, open, compare and change them.

The list keeps its whole state in the URL: filters (?stage=3&cf_vibe=Startup), columns
(?cols=...) and sort (?sort=-applied). A saved view stores that state in three parts, and
"opening" a view means going to the URL built from them, plus ?view=<id> so the page
knows which view is active and can tell whether you changed something since.
"""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.http import QueryDict
from django.urls import reverse

from organizer.customfields.entities import Entity
from organizer.customfields.models import SavedView

from .forms import ApplicationFilterForm
from .selectors import DEFAULT_SORT

# ?view=standard: the plain list, even if a default view exists (no redirect).
STANDARD = "standard"


@dataclass(frozen=True)
class Snapshot:
    """The list state of a URL, in the shape a SavedView stores it."""

    filters: dict[str, list[str]]
    columns: list[str]
    sort: str


def filter_names() -> set[str]:
    """The URL parameters that are filters (built-in and custom), so only those are
    stored; anything else in the URL (page, view, unknown junk) is left out."""
    return set(ApplicationFilterForm().fields) - {"sort"}


def snapshot(query: QueryDict) -> Snapshot:
    """The list state of a query string. Empty values ("Any stage") are dropped, so two
    URLs that show the same list give the same snapshot."""
    names = filter_names()
    filters = {}
    for name in sorted(names):
        values = [value for value in query.getlist(name) if value != ""]
        if values:
            filters[name] = values
    sort = query.get("sort", "")
    # The list always sends its sort along (a hidden field); the default order is stored
    # as "" so that "sorted by default" and "no sort given" count as the same.
    if sort == DEFAULT_SORT:
        sort = ""
    return Snapshot(filters, query.getlist("cols"), sort)


def view_url(view: SavedView) -> str:
    params = QueryDict(mutable=True)
    for name, values in view.filters.items():
        params.setlist(name, values)
    if view.columns:
        params.setlist("cols", view.columns)
    if view.sort:
        params["sort"] = view.sort
    params["view"] = str(view.pk)
    return f"{reverse('applications:list')}?{params.urlencode()}"


def standard_url() -> str:
    return f"{reverse('applications:list')}?view={STANDARD}"


def is_modified(view: SavedView, query: QueryDict) -> bool:
    """Does the list in this URL differ from what the view stores?"""
    current = snapshot(query)
    return (current.filters, current.columns, current.sort) != (
        view.filters,
        view.columns,
        view.sort,
    )


def default_view() -> SavedView | None:
    return SavedView.objects.filter(entity=Entity.APPLICATION, is_default=True).first()


class ViewNameTaken(Exception):  # noqa: N818 (a plain, readable name)
    pass


@transaction.atomic
def save_view(name: str, query: QueryDict, *, make_default: bool = False) -> SavedView:
    """A new view with the list state of this query string."""
    state = snapshot(query)
    view = SavedView(entity=Entity.APPLICATION, name=" ".join(name.split()))
    view.filters, view.columns, view.sort = state.filters, state.columns, state.sort
    try:
        with transaction.atomic():  # a savepoint, so the outer transaction survives
            view.save()
    except IntegrityError as error:  # the unique name constraint
        raise ViewNameTaken from error
    if make_default:
        set_default(view)
    return view


def update_view(view: SavedView, query: QueryDict) -> None:
    """Store the list state of this query string in an existing view."""
    state = snapshot(query)
    view.filters, view.columns, view.sort = state.filters, state.columns, state.sort
    view.save(update_fields=["filters", "columns", "sort", "updated_at"])


@transaction.atomic
def set_default(view: SavedView) -> None:
    """Make this the default view (opened when you go to the list); only one can be."""
    # First clear the old default: the partial unique constraint allows one at a time.
    SavedView.objects.filter(entity=view.entity, is_default=True).exclude(pk=view.pk).update(
        is_default=False
    )
    view.is_default = True
    view.save(update_fields=["is_default", "updated_at"])


def clear_default(view: SavedView) -> None:
    view.is_default = False
    view.save(update_fields=["is_default", "updated_at"])

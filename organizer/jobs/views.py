"""Pages for job postings. Views stay thin: read the request, call forms, selectors and
services, then render a template or redirect."""

from dataclasses import dataclass
from typing import Any

from django.contrib import messages
from django.core.paginator import Page, Paginator
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from organizer.core.http import is_htmx

from . import services
from .forms import InboxFilterForm, PostingForm, TriageForm, company_names
from .models import JobPosting, TriageStatus
from .selectors import INBOX_STATUSES, find_duplicates, inbox_counts, inbox_postings
from .services import TriageError

PAGE_SIZE = 50


# --- Inbox ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Toast:
    """The short message at the bottom of the inbox after an action, maybe with "Undo"."""

    text: str
    tone: str = "neutral"  # "danger" for an error
    undo_url: str = ""  # where "Undo" posts to ("" = no Undo button)
    undo_status: str = ""  # the status "Undo" sets again


# What the message says after each action: "Saved “Data Engineer”."
DONE_TEXT = {
    TriageStatus.SAVED: "Saved",
    TriageStatus.IGNORED: "Ignored",
    TriageStatus.NEW: "Moved back to New:",
}


# The "Keyboard shortcuts" dialog. The keys themselves are handled in static/js/inbox.js:
# change both together.
SHORTCUTS = (
    (("j", "k"), "Next / previous posting"),
    (("s",), "Save"),
    (("i",), "Ignore"),
    (("a",), "Apply (add an application)"),
    (("o",), "Open the job ad"),
    (("e",), "Edit the posting"),
    (("u",), "Undo the last Save / Ignore"),
    (("/",), "Search"),
    (("?",), "Show this list"),
    (("Esc",), "Close this list"),
)


def inbox(request: HttpRequest) -> HttpResponse:
    """New, saved and ignored postings: a list on the left, the selected one on the right.

    The search box and source filter use HTMX's hx-select (like the company list): the
    whole page comes back and HTMX swaps in just the results part.
    """
    return _render_inbox(request, request.GET)


def posting_preview(request: HttpRequest, pk: int) -> HttpResponse:
    """The right-hand side of the inbox for one posting (loaded by inbox.js)."""
    posting = get_object_or_404(_postings(), pk=pk)
    return render(request, "jobs/partials/posting_preview.html", _posting_context(posting))


@require_POST
def posting_triage(request: HttpRequest, pk: int) -> HttpResponse:
    """Save / ignore / move back to New, from the inbox (HTMX) or the detail page.

    From the inbox, the answer is the inbox again, as it was (same tab, search, page): the
    posting has left the list, the one that took its place is selected, and a message with
    "Undo" appears. From the detail page it is a normal POST that redirects back.
    """
    posting = get_object_or_404(JobPosting, pk=pk)
    form = TriageForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Unknown status.")
    status = form.cleaned_data["status"]

    if not is_htmx(request):
        try:
            services.triage(posting, status)
        except TriageError as error:
            messages.error(request, str(error))
        else:  # runs only when the try block raised nothing
            messages.success(request, f"Status: {TriageStatus(status).label}.")
        return redirect(posting)

    query = QueryDict(form.cleaned_data["query"])  # "status=new&q=python" -> a QueryDict
    position = _position_in_inbox(query, posting.pk)  # before it leaves the list
    try:
        previous = services.triage(posting, status)
    except TriageError as error:
        return _render_inbox(request, query, select=posting.pk, toast=Toast(str(error), "danger"))
    if form.cleaned_data["undo"]:
        return _render_inbox(request, query, select=posting.pk)  # it is back: select it
    toast = Toast(
        f"{DONE_TEXT[TriageStatus(status)]} “{posting.title}”.",
        undo_url=reverse("jobs:triage", args=[posting.pk]),
        undo_status=previous,
    )
    return _render_inbox(request, query, position=position, toast=toast)


# --- One posting ---------------------------------------------------------------------------


def posting_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """One posting: what the ad says, its application (if any) and possible duplicates."""
    posting = get_object_or_404(_postings(), pk=pk)
    return render(request, "jobs/posting_detail.html", _posting_context(posting))


def posting_create(request: HttpRequest) -> HttpResponse:
    """Add a posting without an application: it starts as "New" (in the inbox)."""
    form = PostingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        posting = form.save()
        messages.success(request, f"“{posting.title}” added.")
        return redirect(posting)
    return _render_form(request, form, posting=None)


def posting_edit(request: HttpRequest, pk: int) -> HttpResponse:
    posting = get_object_or_404(JobPosting, pk=pk)
    form = PostingForm(request.POST or None, instance=posting)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Changes saved.")
        return redirect(posting)
    return _render_form(request, form, posting=posting)


# --- helpers -------------------------------------------------------------------------------


def _inbox_page(query: QueryDict) -> tuple[InboxFilterForm, dict[str, Any], Page[JobPosting]]:
    """The filter form, its values and the page of postings for an inbox query string."""
    form = InboxFilterForm(query)
    filters = form.values()
    page = Paginator(inbox_postings(**filters), PAGE_SIZE).get_page(query.get("page"))
    return form, filters, page


def _position_in_inbox(query: QueryDict, pk: int) -> int:
    """Where the posting is on its inbox page (0 = first row); 0 when it isn't there."""
    _, _, page = _inbox_page(query)
    pks = [posting.pk for posting in page.object_list]
    return pks.index(pk) if pk in pks else 0


def _render_inbox(
    request: HttpRequest,
    query: QueryDict,
    *,
    select: int | None = None,
    position: int = 0,
    toast: Toast | None = None,
) -> HttpResponse:
    """The inbox page. The posting on the right: `select` (a pk) if it is on the page,
    else the row at `position` (or the last row, when the list got shorter)."""
    form, filters, page = _inbox_page(query)
    rows = list(page.object_list)
    selected = next((posting for posting in rows if posting.pk == select), None)
    if selected is None and rows:
        selected = rows[min(position, len(rows) - 1)]
    counts = inbox_counts()
    context = {
        "form": form,
        "status": filters["status"],
        "is_filtered": bool(filters["search"] or filters["source_id"]),
        "tabs": [(status, status.label, counts[status]) for status in INBOX_STATUSES],
        "page": page,
        # Sent back with every action, so the inbox can be shown again as it is now.
        "query": query.urlencode(),
        "toast": toast,
        "shortcuts": SHORTCUTS,
        **(_posting_context(selected) if selected else {"posting": None}),
    }
    return render(request, "jobs/inbox.html", context)


def _postings() -> QuerySet[JobPosting]:
    # "application__stage" follows the reverse one-to-one from the posting to its
    # application (if there is one) in the same query.
    return JobPosting.objects.select_related("company", "source", "application__stage")


def _posting_context(posting: JobPosting) -> dict[str, Any]:
    """What the detail page and the inbox preview show about one posting."""
    return {
        "posting": posting,
        # posting.application raises an error when there is none. That error is also an
        # AttributeError, so getattr() with a default turns it into None.
        "application": getattr(posting, "application", None),
        "duplicates": find_duplicates(posting),
    }


def _render_form(
    request: HttpRequest, form: PostingForm, posting: JobPosting | None
) -> HttpResponse:
    context = {"form": form, "posting": posting, "company_names": company_names()}
    return render(request, "jobs/posting_form.html", context)

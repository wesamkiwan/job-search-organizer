"""Pages for job postings. Views stay thin: read the request, call forms, selectors and
services, then render a template or redirect."""

from typing import Any

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .forms import InboxFilterForm, PostingForm, company_names
from .models import JobPosting
from .selectors import INBOX_STATUSES, find_duplicates, inbox_counts, inbox_postings

PAGE_SIZE = 50


# --- Inbox ---------------------------------------------------------------------------------


def inbox(request: HttpRequest) -> HttpResponse:
    """New, saved and ignored postings: a list on the left, the selected one on the right.

    The search box and source filter use HTMX's hx-select (like the company list): the
    whole page comes back and HTMX swaps in just the results part.
    """
    form = InboxFilterForm(request.GET)
    filters = form.values()
    page = Paginator(inbox_postings(**filters), PAGE_SIZE).get_page(request.GET.get("page"))
    counts = inbox_counts()
    # The first posting of the page is shown on the right when the page opens.
    selected = page.object_list[0] if page.object_list else None
    context = {
        "form": form,
        "status": filters["status"],
        "is_filtered": bool(filters["search"] or filters["source_id"]),
        "tabs": [(status, status.label, counts[status]) for status in INBOX_STATUSES],
        "page": page,
        **(_posting_context(selected) if selected else {"posting": None}),
    }
    return render(request, "jobs/inbox.html", context)


def posting_preview(request: HttpRequest, pk: int) -> HttpResponse:
    """The right-hand side of the inbox for one posting (loaded by inbox.js)."""
    posting = get_object_or_404(_postings(), pk=pk)
    return render(request, "jobs/partials/posting_preview.html", _posting_context(posting))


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

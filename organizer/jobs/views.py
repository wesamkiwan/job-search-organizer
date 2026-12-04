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
from .bookmarklet import bookmarklet_link
from .forms import ImportForm, InboxFilterForm, PostingForm, TriageForm, company_names
from .importing.capture import CaptureError, parse_capture
from .models import JobPosting, TriageStatus
from .selectors import INBOX_STATUSES, find_duplicates, inbox_counts, inbox_postings
from .services import ImportResult, TriageError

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
    """Add a posting without an application: it starts as "New" (in the inbox).

    After "Import from link" (?import=1), the form starts filled in with what was read,
    and the values the form doesn't show (cleaned HTML, dates, raw data) are added when
    you save, provided the link in the form is still the imported one.
    """
    pending = _pending_import(request)
    form = PostingForm(request.POST or None, initial=pending["initial"] if pending else None)
    if request.method == "POST" and form.is_valid():
        posting = form.save(commit=False)
        if pending and form.cleaned_data.get("url", pending["url"]) == pending["url"]:
            keep_html = not form.description_changed()
            services.apply_import_extras(posting, pending["extras"], keep_html=keep_html)
        posting.save()
        form.save_m2m()  # save(commit=False) leaves the many-to-many fields for later
        request.session.pop(IMPORT_SESSION_KEY, None)
        messages.success(request, f"“{posting.title}” added.")
        return redirect(posting)
    return _render_form(request, form, posting=None, pending=pending)


# The import waits here (in the session) between "Import from link" and saving the form.
IMPORT_SESSION_KEY = "posting_import"


def posting_import(request: HttpRequest) -> HttpResponse:
    """Paste a link: the page is read and "Add posting" opens filled in. Saves nothing.

    The result goes into the SESSION (stored on the server, linked to your browser by a
    cookie) rather than into hidden form fields: the description and the raw data can be
    large, and the browser can't change what is kept on the server.
    """
    form = ImportForm(request.POST or None)
    result = None
    if request.method == "POST" and form.is_valid():
        result = services.prepare_import(form.cleaned_data["url"])
        if result.outcome != "duplicate":
            return _open_filled_form(request, result)
    return render(request, "jobs/posting_import.html", {"form": form, "result": result})


def posting_capture(request: HttpRequest) -> HttpResponse:
    """Where the bookmarklet sends a job. Saves nothing: "Add posting" opens filled in.

    The bookmarklet opens this page (GET) with the data after "#"; capture.js on the page
    posts it. So the POST comes from our own page, with the login and the CSRF token, and
    no other website needs permission to post to the app. See docs/adr/0010.
    """
    error = ""
    if request.method == "POST":
        try:
            page = parse_capture(request.POST.get("data", ""))
        except CaptureError as problem:
            error = str(problem)
        else:
            result = services.prepare_capture(page)
            if result.outcome != "duplicate":
                return _open_filled_form(request, result)
            context = {"form": ImportForm(), "result": result}
            return render(request, "jobs/posting_import.html", context)
    return render(request, "jobs/posting_capture.html", {"error": error})


def bookmarklet_settings(request: HttpRequest) -> HttpResponse:
    """Settings → Bookmarklet: the button to drag to the favourites bar."""
    # The bookmarklet runs on other websites, so it needs the full address of the app.
    capture_url = request.build_absolute_uri(reverse("jobs:capture"))
    context = {"bookmarklet": bookmarklet_link(capture_url)}
    return render(request, "jobs/bookmarklet_settings.html", context)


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


def _open_filled_form(request: HttpRequest, result: ImportResult) -> HttpResponse:
    """Keep the import in the session and open "Add posting", which reads it from there."""
    request.session[IMPORT_SESSION_KEY] = {
        "url": result.url,
        "host": result.host,
        "outcome": result.outcome,
        "message": result.message,
        "filled": result.filled,
        "initial": result.initial,
        "extras": result.extras,
    }
    return redirect(f"{reverse('jobs:create')}?import=1")


def _pending_import(request: HttpRequest) -> dict[str, Any] | None:
    """The import waiting in the session for the "Add posting" form, if any.

    Opening "Add posting" normally (without ?import=1) forgets an old, unsaved import,
    so it can't fill in a form you started fresh.
    """
    if request.method == "GET" and "import" not in request.GET:
        request.session.pop(IMPORT_SESSION_KEY, None)
        return None
    pending: dict[str, Any] | None = request.session.get(IMPORT_SESSION_KEY)
    return pending


def _render_form(
    request: HttpRequest,
    form: PostingForm,
    posting: JobPosting | None,
    pending: dict[str, Any] | None = None,
) -> HttpResponse:
    context = {
        "form": form,
        "posting": posting,
        "company_names": company_names(),
        "pending": pending,
        "import_form": ImportForm() if posting is None and pending is None else None,
    }
    return render(request, "jobs/posting_form.html", context)

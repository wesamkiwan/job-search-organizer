"""Pages for applications. Views stay thin: read the request, call forms, selectors and
services, then render a template or redirect."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import QuerySet
from django.forms import BaseForm
from django.http import HttpRequest, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_POST

from organizer.core.csv import csv_response
from organizer.core.forms import form_errors_to_messages
from organizer.core.http import is_htmx
from organizer.customfields.entities import Entity
from organizer.customfields.models import SavedView
from organizer.documents.forms import SendDocumentForm
from organizer.documents.selectors import sent_documents_for
from organizer.jobs.forms import PostingForm, company_names
from organizer.jobs.models import JobPosting

from . import saved_views, services
from .columns import Column, available_columns, resolve_columns
from .forms import (
    ApplicationFilterForm,
    ApplicationForm,
    CloseForm,
    EventForm,
    SaveViewForm,
    StageChangeForm,
    TaskForm,
)
from .models import Application, PipelineStage
from .selectors import BOARD_CLOSED_DAYS, application_list, board_columns
from .services import ApplicationError

PAGE_SIZE = 25


def application_list_view(request: HttpRequest) -> HttpResponse:
    """The list of applications with search, filters, sorting and pages.

    Normal request → the whole page. HTMX request (typing in the search box, changing a
    filter, clicking a column header) → only the results part, which HTMX swaps in.
    """
    # Going to the plain list address opens your default view, if you have one.
    if not request.GET and (default := saved_views.default_view()):
        return redirect(saved_views.view_url(default))
    active_view = _active_view(request)

    form = ApplicationFilterForm(request.GET)
    filters = form.filters()
    # Paginator splits the results into pages; get_page() copes with ?page=abc or 999.
    page = Paginator(application_list(filters), PAGE_SIZE).get_page(request.GET.get("page"))
    # The columns come from the URL too (?cols=company&cols=cf:referral), like the filters.
    available = available_columns()
    columns = resolve_columns(request.GET.getlist("cols"), available)

    context = {
        "form": form,
        "filters": filters,
        "page": page,
        "columns": columns,
        # One entry per row: the application and, per column, a custom field's value
        # ready to show (None for built-in columns, which the template draws itself).
        "rows": [
            (application, [(column, column.display(application)) for column in columns])
            for application in page.object_list
        ],
        "column_picker": _column_picker(columns, available),
        "cols_in_url": "cols" in request.GET,
        "has_any_application": Application.objects.exists(),
        # Saved views: the menu, the one in use, and whether you changed its setup.
        "saved_views": [
            (view, saved_views.view_url(view))
            for view in SavedView.objects.filter(entity=Entity.APPLICATION)
        ],
        "active_view": active_view,
        "view_modified": active_view is not None
        and saved_views.is_modified(active_view, request.GET),
        "save_view_form": SaveViewForm(initial={"query": _list_query(request)}),
        "standard_url": saved_views.standard_url(),
    }
    template = (
        "applications/partials/application_results.html"
        if is_htmx(request)
        else "applications/application_list.html"
    )
    response = render(request, template, context)
    # The same URL returns a full page OR a fragment, depending on that header. "Vary"
    # tells browsers and caches to keep them apart (otherwise the Back button could show
    # a bare fragment).
    patch_vary_headers(response, ("HX-Request",))
    return response


def _active_view(request: HttpRequest) -> SavedView | None:
    """The saved view named by ?view=<id>, if it exists."""
    view_id = request.GET.get("view", "")
    if not view_id.isdigit():
        return None
    return SavedView.objects.filter(pk=view_id, entity=Entity.APPLICATION).first()


def _list_query(request: HttpRequest) -> str:
    """The current query string without page and view (the setup a view would store)."""
    query = request.GET.copy()
    for name in ("page", "view"):
        query.pop(name, None)
    return query.urlencode()


def _back_to_list(query: str) -> HttpResponse:
    # Re-encoded through QueryDict, and always to the list's own path.
    return redirect(f"{reverse('applications:list')}?{QueryDict(query).urlencode()}")


def application_export(request: HttpRequest) -> HttpResponse:
    """The list as a CSV file: ALL applications matching the current filters (not just
    one page), in the current order, with the columns you see."""
    filters = ApplicationFilterForm(request.GET).filters()
    columns = resolve_columns(request.GET.getlist("cols"), available_columns())
    rows = (
        [column.text(application) for column in columns]
        for application in application_list(filters)
    )
    filename = f"applications-{timezone.localdate():%Y-%m-%d}.csv"
    return csv_response(filename, [column.label for column in columns], rows)


# --- Saved views ---------------------------------------------------------------------------


@require_POST
def view_save(request: HttpRequest) -> HttpResponse:
    form = SaveViewForm(request.POST)
    query = request.POST.get("query", "")
    if not form.is_valid():
        form_errors_to_messages(request, form)
        return _back_to_list(query)
    try:
        view = saved_views.save_view(
            form.cleaned_data["name"],
            QueryDict(form.cleaned_data["query"]),
            make_default=form.cleaned_data["make_default"],
        )
    except saved_views.ViewNameTaken:
        messages.error(request, "A view with this name already exists. Choose another name.")
        return _back_to_list(query)
    messages.success(request, f"View “{view.name}” saved.")
    return redirect(saved_views.view_url(view))


@require_POST
def view_update(request: HttpRequest, pk: int) -> HttpResponse:
    view = get_object_or_404(SavedView, pk=pk, entity=Entity.APPLICATION)
    saved_views.update_view(view, QueryDict(request.POST.get("query", "")))
    messages.success(request, f"View “{view.name}” updated.")
    return redirect(saved_views.view_url(view))


@require_POST
def view_default(request: HttpRequest, pk: int) -> HttpResponse:
    """Make the view the default, or (if it already is) stop it being the default."""
    view = get_object_or_404(SavedView, pk=pk, entity=Entity.APPLICATION)
    if view.is_default:
        saved_views.clear_default(view)
        messages.success(request, f"“{view.name}” is no longer opened by default.")
    else:
        saved_views.set_default(view)
        messages.success(request, f"“{view.name}” now opens when you go to the list.")
    return redirect(saved_views.view_url(view))


@require_POST
def view_delete(request: HttpRequest, pk: int) -> HttpResponse:
    view = get_object_or_404(SavedView, pk=pk, entity=Entity.APPLICATION)
    name = view.name
    view.delete()
    messages.success(request, f"View “{name}” deleted.")
    return redirect(saved_views.standard_url())


def _column_picker(shown: list[Column], available: dict[str, Column]) -> list[tuple[Column, bool]]:
    """(column, is shown) for the "Columns" dialog: the shown ones first, in their order,
    then the others in the registry's order."""
    shown_keys = [column.key for column in shown]
    rest = [column for key, column in available.items() if key not in shown_keys]
    return [(column, True) for column in shown] + [(column, False) for column in rest]


# --- Kanban board ------------------------------------------------------------------------


def application_board(request: HttpRequest) -> HttpResponse:
    """The kanban board: one column per stage. Dragging a card calls application_move."""
    context = {"columns": board_columns(), "closed_days": BOARD_CLOSED_DAYS}
    return render(request, "applications/application_board.html", context)


@require_POST
def application_move(request: HttpRequest, pk: int) -> JsonResponse:
    """Move a card to another column (called by static/js/board.js after a drop).

    Answers with JSON instead of a page: the browser only needs to know "OK" (and the
    message to show) or the error, so it can put the card back.
    """
    application = get_object_or_404(_applications(), pk=pk)
    try:
        stage = PipelineStage.objects.get(pk=request.POST.get("stage", ""))
    except (PipelineStage.DoesNotExist, ValueError):  # missing, unknown or not a number
        return JsonResponse({"error": "Unknown stage."}, status=400)
    try:
        services.change_stage(application, stage)
    except ApplicationError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"message": f"“{application.posting.title}” moved to “{stage}”."})


# --- Add / edit ----------------------------------------------------------------------------


def application_create(request: HttpRequest) -> HttpResponse:
    """One page, two forms: the job (JobPosting) and the application.

    prefix= keeps their fields apart in the HTML ("posting-title", "application-notes").
    Both are validated; only if BOTH are valid is anything saved, in one transaction.
    """
    # ?company=<name> (from a company page's "Add application" button) pre-fills the company.
    initial = {"company_name": request.GET.get("company", "")}
    posting_form = PostingForm(request.POST or None, prefix="posting", initial=initial)
    application_form = ApplicationForm(request.POST or None, prefix="application")

    if request.method == "POST" and _all_valid(posting_form, application_form):
        with transaction.atomic():
            posting = posting_form.save()
            # commit=False: build the object but don't save yet; the service saves it.
            application = application_form.save(commit=False)
            application.posting = posting
            services.create_application(application)
            application_form.save_m2m()  # tags can only be saved once the row exists
        messages.success(request, f"Application for “{posting.title}” added.")
        return redirect(application)  # redirect() calls application.get_absolute_url()

    return _render_form(request, posting_form, application_form, application=None)


def application_create_for_posting(request: HttpRequest, posting_pk: int) -> HttpResponse:
    """Apply for a posting that already exists (from the inbox or the posting's page).

    Only the application form: the job is shown as a summary. A posting has at most one
    application, so when it already has one, that one is opened instead.
    """
    posting = get_object_or_404(JobPosting.objects.select_related("company"), pk=posting_pk)
    existing = Application.objects.filter(posting=posting).first()
    if existing:
        messages.info(request, "This job already has an application.")
        return redirect(existing)

    application_form = ApplicationForm(request.POST or None, prefix="application")
    if request.method == "POST" and application_form.is_valid():
        with transaction.atomic():
            application = application_form.save(commit=False)
            application.posting = posting
            services.create_application(application)  # also sets the posting's status
            application_form.save_m2m()
        messages.success(request, f"Application for “{posting.title}” added.")
        return redirect(application)

    return _render_form(request, None, application_form, application=None, posting=posting)


def application_edit(request: HttpRequest, pk: int) -> HttpResponse:
    application = get_object_or_404(_applications(), pk=pk)
    posting_form = PostingForm(request.POST or None, instance=application.posting, prefix="posting")
    application_form = ApplicationForm(
        request.POST or None, instance=application, prefix="application"
    )

    if request.method == "POST" and _all_valid(posting_form, application_form):
        with transaction.atomic():
            posting_form.save()
            application_form.save()
        messages.success(request, "Changes saved.")
        return redirect(application)

    return _render_form(request, posting_form, application_form, application=application)


def _all_valid(*forms: BaseForm) -> bool:
    # Validate EVERY form first, then combine. `a.is_valid() and b.is_valid()` (or all()
    # over a generator) would stop at the first invalid form, and the second one would
    # never show its errors.
    results = [form.is_valid() for form in forms]
    return all(results)


def _render_form(
    request: HttpRequest,
    posting_form: PostingForm | None,
    application_form: ApplicationForm,
    application: Application | None,
    posting: JobPosting | None = None,
) -> HttpResponse:
    """posting_form None: the job already exists (`posting`) and is shown as a summary."""
    context = {
        "posting_form": posting_form,
        "application_form": application_form,
        "application": application,
        "posting": posting,
        "company_names": company_names() if posting_form else [],
    }
    return render(request, "applications/application_form.html", context)


# --- Detail page ---------------------------------------------------------------------------


def application_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Everything about one application: details, timeline, and the actions."""
    application = get_object_or_404(_applications(), pk=pk)
    context = {
        "application": application,
        "posting": application.posting,
        "events": application.events.select_related("from_stage", "to_stage"),
        "tasks": application.tasks.all(),
        "task_form": TaskForm(),
        "stage_form": StageChangeForm(application=application),
        "close_form": CloseForm(),
        "event_form": EventForm(),
        # From the documents app, through its own selectors and forms (cross-app reads
        # go through the app that owns the data).
        "sent_documents": sent_documents_for(application),
        "send_document_form": SendDocumentForm(application=application),
    }
    return render(request, "applications/application_detail.html", context)


def _applications() -> QuerySet[Application]:
    """Applications with what the detail and edit pages show, loaded in one query."""
    return Application.objects.select_related(
        "posting__company", "posting__source", "stage", "outcome_stage", "referred_by"
    )


# The actions below only accept POST (they change data): @require_POST answers anything
# else with "405 Method Not Allowed". After the action they redirect back to the detail
# page (Post/Redirect/Get), with a success or error message.


@require_POST
def application_change_stage(request: HttpRequest, pk: int) -> HttpResponse:
    application = get_object_or_404(_applications(), pk=pk)
    form = StageChangeForm(request.POST, application=application)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.change_stage(
                application, data["stage"], occurred_at=data["occurred_at"], note=data["note"]
            )
        except ApplicationError as error:
            messages.error(request, str(error))
        else:  # runs only if there was no exception
            messages.success(request, f"Moved to “{data['stage']}”.")
    else:
        form_errors_to_messages(request, form)
    return redirect(application)


@require_POST
def application_close(request: HttpRequest, pk: int) -> HttpResponse:
    application = get_object_or_404(_applications(), pk=pk)
    form = CloseForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.close_application(
                application,
                stage=data["stage"],
                reason=data["reason"],
                details=data["details"],
                occurred_at=data["occurred_at"],
            )
        except ApplicationError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"Application closed as “{data['stage']}”.")
    else:
        form_errors_to_messages(request, form)
    return redirect(application)


@require_POST
def application_add_event(request: HttpRequest, pk: int) -> HttpResponse:
    application = get_object_or_404(Application, pk=pk)
    form = EventForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.add_event(
                application,
                kind=data["kind"],
                summary=data["summary"],
                details=data["details"],
                occurred_at=data["occurred_at"],
            )
        except ApplicationError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, "Added to the timeline.")
    else:
        form_errors_to_messages(request, form)
    return redirect(application)


@require_POST
def application_delete(request: HttpRequest, pk: int) -> HttpResponse:
    application = get_object_or_404(_applications(), pk=pk)
    title = application.posting.title
    services.delete_application(application)
    messages.success(request, f"Application for “{title}” deleted. The job posting was kept.")
    return redirect("applications:list")

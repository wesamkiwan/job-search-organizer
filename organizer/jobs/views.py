"""Pages for job postings. Views stay thin: read the request, call forms, selectors and
services, then render a template or redirect."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .forms import PostingForm, company_names
from .models import JobPosting
from .selectors import find_duplicates


def posting_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """One posting: what the ad says, its application (if any) and possible duplicates."""
    # "application__stage" follows the reverse one-to-one from the posting to its
    # application (if there is one) in the same query.
    queryset = JobPosting.objects.select_related("company", "source", "application__stage")
    posting = get_object_or_404(queryset, pk=pk)
    context = {
        "posting": posting,
        # posting.application raises an error when there is none. That error is also an
        # AttributeError, so getattr() with a default turns it into None.
        "application": getattr(posting, "application", None),
        "duplicates": find_duplicates(posting),
    }
    return render(request, "jobs/posting_detail.html", context)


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


def _render_form(
    request: HttpRequest, form: PostingForm, posting: JobPosting | None
) -> HttpResponse:
    context = {"form": form, "posting": posting, "company_names": company_names()}
    return render(request, "jobs/posting_form.html", context)

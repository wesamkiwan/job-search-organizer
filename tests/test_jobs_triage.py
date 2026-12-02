"""Triage: Save / Ignore / Back to New, the service rules, the inbox answer and Undo."""

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.applications import services as application_services
from organizer.jobs import services
from organizer.jobs.models import JobPosting, TriageStatus
from organizer.jobs.services import TriageError
from tests.factories import ApplicationFactory, JobPostingFactory, stage

pytestmark = pytest.mark.django_db

HTMX = {"HX-Request": "true"}  # the header HTMX adds to its requests


def triage_url(posting: JobPosting) -> str:
    return reverse("jobs:triage", args=[posting.pk])


def with_application(posting: JobPosting) -> JobPosting:
    application_services.create_application(
        ApplicationFactory.build(posting=posting, stage=stage("Applied"))
    )
    posting.refresh_from_db()
    return posting


# --- The service -----------------------------------------------------------------------


def test_triage_sets_the_status_and_returns_the_old_one() -> None:
    posting = JobPostingFactory.create()
    assert services.triage(posting, TriageStatus.IGNORED) == TriageStatus.NEW
    posting.refresh_from_db()
    assert posting.triage_status == TriageStatus.IGNORED


def test_triage_to_the_same_status_changes_nothing() -> None:
    posting = JobPostingFactory.create()
    before = posting.updated_at
    assert services.triage(posting, TriageStatus.NEW) == TriageStatus.NEW
    posting.refresh_from_db()
    assert posting.updated_at == before  # not even saved


def test_applied_cannot_be_set_by_hand() -> None:
    with pytest.raises(TriageError, match="adding an application"):
        services.triage(JobPostingFactory.create(), TriageStatus.APPLIED)


def test_posting_with_application_cannot_be_triaged() -> None:
    posting = with_application(JobPostingFactory.create())
    with pytest.raises(TriageError, match="its stage decides"):
        services.triage(posting, TriageStatus.IGNORED)
    posting.refresh_from_db()
    assert posting.triage_status == TriageStatus.APPLIED


# --- From the detail page (a normal POST) ----------------------------------------------


def test_detail_page_triage_redirects_back(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    page = admin_client.get(posting.get_absolute_url())
    assertContains(page, 'data-action="save"')
    assertNotContains(page, 'data-action="new"')  # it is already new
    response = admin_client.post(triage_url(posting), {"status": "saved"}, follow=True)
    assertRedirects(response, posting.get_absolute_url())
    assertContains(response, "Status: Saved.")
    posting.refresh_from_db()
    assert posting.triage_status == TriageStatus.SAVED


def test_detail_page_shows_the_error(admin_client: Client) -> None:
    posting = with_application(JobPostingFactory.create())
    page = admin_client.get(posting.get_absolute_url())
    assertNotContains(page, 'data-action="save"')  # no buttons with an application
    response = admin_client.post(triage_url(posting), {"status": "ignored"}, follow=True)
    assertContains(response, "its stage decides the status")


def test_triage_needs_a_valid_status_and_post(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    assert admin_client.post(triage_url(posting), {"status": "nonsense"}).status_code == 400
    assert admin_client.get(triage_url(posting)).status_code == 405  # require_POST


# --- From the inbox (HTMX) -------------------------------------------------------------


def test_preview_buttons_are_sent_by_htmx(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    response = admin_client.get(reverse("jobs:preview", args=[posting.pk]))
    assertContains(response, f'hx-post="{triage_url(posting)}"')
    assertContains(response, 'hx-include="#inbox-query"')


# The posting leaves the "New" list, the next one is selected, and Undo is offered.
def test_inbox_triage_answers_with_the_inbox(admin_client: Client) -> None:
    first = JobPostingFactory.create(title="First", found_at="2026-03-01T10:00:00Z")
    second = JobPostingFactory.create(title="Second", found_at="2026-02-01T10:00:00Z")
    third = JobPostingFactory.create(title="Third", found_at="2026-01-01T10:00:00Z")
    response = admin_client.post(
        triage_url(second), {"status": "ignored", "query": "status=new"}, headers=HTMX
    )
    assert list(response.context["page"].object_list) == [first, third]
    assert response.context["posting"] == third  # took the place of "second"
    toast = response.context["toast"]
    assert toast.text == "Ignored “Second”."
    assert (toast.undo_url, toast.undo_status) == (triage_url(second), "new")
    assertContains(response, 'data-action="undo"')
    assert response.context["tabs"][2][1:] == ("Ignored", 1)  # counts updated


# The last row of the list: the row before it is selected instead.
def test_inbox_triage_of_the_last_row(admin_client: Client) -> None:
    first = JobPostingFactory.create(found_at="2026-03-01T10:00:00Z")
    last = JobPostingFactory.create(found_at="2026-01-01T10:00:00Z")
    response = admin_client.post(triage_url(last), {"status": "saved", "query": ""}, headers=HTMX)
    assert response.context["posting"] == first
    assert response.context["toast"].text.startswith("Saved")


# The query keeps the inbox as it was: here the saved tab with a search.
def test_inbox_triage_keeps_tab_and_search(admin_client: Client) -> None:
    posting = JobPostingFactory.create(title="Python Dev", triage_status=TriageStatus.SAVED)
    JobPostingFactory.create(title="Python Lead", triage_status=TriageStatus.SAVED)
    JobPostingFactory.create(title="Java Dev", triage_status=TriageStatus.SAVED)
    query = "status=saved&q=python"
    response = admin_client.post(
        triage_url(posting), {"status": "new", "query": query}, headers=HTMX
    )
    assert [p.title for p in response.context["page"].object_list] == ["Python Lead"]
    assert response.context["query"] == query
    assert response.context["toast"].text == "Moved back to New: “Python Dev”."


def test_undo_brings_the_posting_back_and_selects_it(admin_client: Client) -> None:
    JobPostingFactory.create(found_at="2026-03-01T10:00:00Z")
    posting = JobPostingFactory.create(found_at="2026-01-01T10:00:00Z")
    admin_client.post(
        triage_url(posting), {"status": "ignored", "query": "status=new"}, headers=HTMX
    )
    response = admin_client.post(
        triage_url(posting), {"status": "new", "query": "status=new", "undo": "on"}, headers=HTMX
    )
    posting.refresh_from_db()
    assert posting.triage_status == TriageStatus.NEW
    assert response.context["posting"] == posting
    assert response.context["toast"] is None  # no message for the undo itself


def test_inbox_triage_error_is_shown_as_message(admin_client: Client) -> None:
    posting = with_application(JobPostingFactory.create())
    JobPosting.objects.filter(pk=posting.pk).update(triage_status=TriageStatus.SAVED)
    response = admin_client.post(
        triage_url(posting), {"status": "ignored", "query": "status=saved"}, headers=HTMX
    )
    toast = response.context["toast"]
    assert toast.tone == "danger"
    assert "its stage decides" in toast.text
    assert not toast.undo_url
    assert response.context["posting"].pk == posting.pk  # still selected

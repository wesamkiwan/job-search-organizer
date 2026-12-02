"""The inbox: tabs, search, source filter, duplicate badges, the preview and the sidebar."""

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from organizer.jobs import views
from organizer.jobs.forms import InboxFilterForm
from organizer.jobs.models import TriageStatus
from organizer.jobs.selectors import inbox_counts, inbox_postings
from tests.factories import CompanyFactory, JobPostingFactory, SourceFactory

pytestmark = pytest.mark.django_db

INBOX_URL = reverse("jobs:inbox")


# --- Selectors -------------------------------------------------------------------------


def test_inbox_postings_by_status_newest_first() -> None:
    older = JobPostingFactory.create(found_at="2026-01-01T10:00:00Z")
    newer = JobPostingFactory.create(found_at="2026-02-01T10:00:00Z")
    saved = JobPostingFactory.create(triage_status=TriageStatus.SAVED)
    assert list(inbox_postings()) == [newer, older]  # "new" by default
    assert list(inbox_postings(TriageStatus.SAVED)) == [saved]


def test_inbox_search_and_source_filter() -> None:
    linkedin = SourceFactory.create(name="LinkedIn")
    match = JobPostingFactory.create(title="Data Engineer", source=linkedin)
    JobPostingFactory.create(title="Data Analyst")  # other source
    JobPostingFactory.create(title="Designer", source=linkedin)
    by_company = JobPostingFactory.create(company=CompanyFactory.create(name="Datawerk"))
    by_raw_name = JobPostingFactory.create(company=None, company_name_raw="Datahaus")
    by_city = JobPostingFactory.create(city="Datteln")
    assert set(inbox_postings(search=" data ")) >= {match, by_company, by_raw_name}
    assert by_city in inbox_postings(search="datteln")
    assert list(inbox_postings(search="data", source_id=linkedin.pk)) == [match]


# has_duplicate comes from the database for every row (one query, no loop in Python).
def test_inbox_marks_possible_duplicates() -> None:
    first = JobPostingFactory.create(url="https://acme.de/jobs/7")
    second = JobPostingFactory.create(url="https://www.acme.de/jobs/7/")
    alone = JobPostingFactory.create(url="https://acme.de/jobs/8")
    no_signals = JobPostingFactory.create(company=None, company_name_raw="", url="")
    JobPostingFactory.create(company=None, company_name_raw="", url="")  # also no signals
    # has_duplicate is added by annotate(), so mypy doesn't know it.
    flags = {p.pk: p.has_duplicate for p in inbox_postings()}  # type: ignore[attr-defined]
    assert flags[first.pk] and flags[second.pk]
    assert not flags[alone.pk]
    assert not flags[no_signals.pk]  # empty signals never match each other


def test_inbox_counts() -> None:
    JobPostingFactory.create_batch(2)
    JobPostingFactory.create(triage_status=TriageStatus.IGNORED)
    JobPostingFactory.create(triage_status=TriageStatus.APPLIED)  # not an inbox tab
    assert inbox_counts() == {"new": 2, "saved": 0, "ignored": 1}


# Broken query strings fall back to the defaults instead of an error.
def test_filter_form_ignores_invalid_values() -> None:
    form = InboxFilterForm({"status": "nonsense", "source": "999", "q": "x" * 200})
    assert form.values() == {"status": "new", "search": "", "source_id": None}


# --- The page --------------------------------------------------------------------------


def test_inbox_page_lists_new_postings_and_previews_the_first(admin_client: Client) -> None:
    JobPostingFactory.create(title="Older one", found_at="2026-01-01T10:00:00Z")
    JobPostingFactory.create(
        title="Newest one", found_at="2026-02-01T10:00:00Z", description_text="Great team."
    )
    JobPostingFactory.create(title="Saved one", triage_status=TriageStatus.SAVED)
    response = admin_client.get(INBOX_URL)
    assertContains(response, "Older one")
    assertNotContains(response, "Saved one")
    assert response.context["posting"].title == "Newest one"  # shown on the right
    assertContains(response, "Great team.")
    assert response.context["tabs"][0][1:] == ("New", 2)


def test_inbox_saved_tab(admin_client: Client) -> None:
    JobPostingFactory.create(title="Saved one", triage_status=TriageStatus.SAVED)
    response = admin_client.get(INBOX_URL, {"status": "saved"})
    assertContains(response, "Saved one")
    assert response.context["status"] == "saved"  # the open tab


def test_inbox_shows_duplicate_badge(admin_client: Client) -> None:
    JobPostingFactory.create(url="https://acme.de/jobs/7")
    JobPostingFactory.create(url="https://acme.de/jobs/7?ref=mail")
    response = admin_client.get(INBOX_URL)
    assertContains(response, "Possible duplicate")


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ({}, "Nothing new"),
        ({"status": "saved"}, "Nothing saved"),
        ({"status": "ignored"}, "Nothing ignored"),
        ({"q": "python"}, "No postings match"),
    ],
)
def test_inbox_empty_states(admin_client: Client, query: dict[str, str], message: str) -> None:
    response = admin_client.get(INBOX_URL, query)
    assertContains(response, message)
    assert response.context["posting"] is None


def test_inbox_pages(admin_client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(views, "PAGE_SIZE", 2)
    JobPostingFactory.create_batch(3)
    response = admin_client.get(INBOX_URL)
    assertContains(response, "Page 1 of 2")
    assertContains(response, "?page=2")
    response = admin_client.get(INBOX_URL, {"page": 2})
    assertContains(response, "?page=1")


def test_preview_returns_just_the_posting(admin_client: Client) -> None:
    posting = JobPostingFactory.create(title="Data Engineer", url="https://acme.de/jobs/1")
    response = admin_client.get(reverse("jobs:preview", args=[posting.pk]))
    assertContains(response, "Data Engineer")
    assertContains(response, 'data-action="open-ad"')
    assertNotContains(response, "<html")  # a part of a page, not a whole page
    assert admin_client.get(reverse("jobs:preview", args=[999])).status_code == 404


def test_sidebar_shows_number_of_new_postings(admin_client: Client) -> None:
    response = admin_client.get(reverse("applications:list"))
    assertNotContains(response, " new</span>")  # nothing new: no number
    JobPostingFactory.create_batch(3)
    response = admin_client.get(reverse("applications:list"))
    assertContains(response, '3<span class="sr-only"> new</span>')


# The keys themselves are handled by static/js/inbox.js; the page lists them.
def test_inbox_lists_the_keyboard_shortcuts(admin_client: Client) -> None:
    response = admin_client.get(INBOX_URL)
    assertContains(response, 'id="shortcut-help"')
    assertContains(response, "Undo the last Save / Ignore")
    assertContains(response, "data-inbox")  # inbox.js only reacts to keys on this page

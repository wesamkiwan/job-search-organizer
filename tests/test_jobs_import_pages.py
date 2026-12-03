"""The "Import from link" page and the filled-in "Add posting" form (fake download)."""

from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.jobs import services, views
from organizer.jobs.forms import PostingForm
from organizer.jobs.importing.fetch import FetchedPage, FetchError
from organizer.jobs.models import JobPosting
from organizer.sources.models import Source
from tests.factories import JobPostingFactory

pytestmark = pytest.mark.django_db

IMPORT_URL = reverse("jobs:import")
CREATE_URL = reverse("jobs:create")
FILLED_URL = f"{CREATE_URL}?import=1"
JOB_URL = "https://jobs.example/python-developer-42"
JOB_BOARD_HTML = (Path(__file__).parent / "fixtures" / "importing" / "job_board.html").read_text(
    encoding="utf-8"
)


@pytest.fixture
def fake_internet(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every download "finds" the job-board sample page. Returns the downloaded links."""
    calls: list[str] = []

    def fake_fetch(url: str) -> FetchedPage:
        calls.append(url)
        return FetchedPage(url=url, html=JOB_BOARD_HTML)

    monkeypatch.setattr(services, "fetch_page", fake_fetch)
    return calls


def form_data(form: PostingForm, **changes: Any) -> dict[str, Any]:
    """What the browser would send back for the form as shown (initial values), plus changes."""
    data = {name: form[name].value() for name in form.fields}
    data.update(changes)
    return {name: value for name, value in data.items() if value is not None}


# --- The import page -----------------------------------------------------------------------


def test_import_page_loads(admin_client: Client) -> None:
    response = admin_client.get(IMPORT_URL)
    assert response.status_code == 200
    assertContains(response, "Read the ad")
    assertContains(response, 'action="/postings/import/"')


def test_import_needs_a_valid_link(admin_client: Client, fake_internet: list[str]) -> None:
    response = admin_client.post(IMPORT_URL, {"url": "not a link"})
    assert response.status_code == 200
    assertContains(response, "Enter a valid URL.")
    assert fake_internet == []


def test_a_link_without_scheme_gets_https(admin_client: Client, fake_internet: list[str]) -> None:
    admin_client.post(IMPORT_URL, {"url": "jobs.example/python-developer-42"})
    assert fake_internet == [JOB_URL]


def test_import_redirects_to_the_filled_in_form(
    admin_client: Client, fake_internet: list[str]
) -> None:
    response = admin_client.post(IMPORT_URL, {"url": JOB_URL})
    assertRedirects(response, FILLED_URL)

    response = admin_client.get(FILLED_URL)
    assertContains(response, "Read from <strong>jobs.example</strong>: 10 fields filled in.")
    form = response.context["form"]
    assert form["title"].value() == "Python Developer (m/w/d)"
    assert form["company_name"].value() == "Nordlicht Software GmbH"
    assert form["url"].value() == JOB_URL
    assert form["source"].value() == Source.objects.get(name="Company website").pk
    assert form["salary_min"].value() == 55000
    assertNotContains(response, "Import from link")  # no second import box


def test_saving_the_filled_in_form_keeps_everything(
    admin_client: Client, fake_internet: list[str]
) -> None:
    admin_client.post(IMPORT_URL, {"url": JOB_URL})
    shown = admin_client.get(FILLED_URL)
    # The browser sends the textarea's line breaks as \r\n: still "unchanged".
    text = shown.context["form"]["description_text"].value().replace("\n", "\r\n")
    response = admin_client.post(
        FILLED_URL, form_data(shown.context["form"], description_text=text)
    )

    posting = JobPosting.objects.get()
    assertRedirects(response, posting.get_absolute_url())
    assert posting.title == "Python Developer (m/w/d)"
    assert posting.company is not None
    assert posting.company.name == "Nordlicht Software GmbH"
    assert posting.description_html.startswith("<p>Wir suchen dich!</p>")
    assert "• Code reviews" in posting.description_text
    assert str(posting.date_posted) == "2026-11-28"
    assert posting.postal_code == "20457"
    assert posting.posting_language == "de"
    assert posting.raw_data["found_via"] == "json-ld"
    assert posting.triage_status == "new"
    assert views.IMPORT_SESSION_KEY not in admin_client.session  # used up


def test_your_own_description_replaces_the_imported_html(
    admin_client: Client, fake_internet: list[str]
) -> None:
    admin_client.post(IMPORT_URL, {"url": JOB_URL})
    shown = admin_client.get(FILLED_URL)
    admin_client.post(FILLED_URL, form_data(shown.context["form"], description_text="My summary"))
    posting = JobPosting.objects.get()
    assert posting.description_text == "My summary"
    assert posting.description_html == ""
    assert posting.raw_data["found_via"] == "json-ld"  # the rest is still kept


def test_a_changed_link_drops_the_imported_extras(
    admin_client: Client, fake_internet: list[str]
) -> None:
    admin_client.post(IMPORT_URL, {"url": JOB_URL})
    shown = admin_client.get(FILLED_URL)
    other = "https://jobs.example/something-else"
    admin_client.post(FILLED_URL, form_data(shown.context["form"], url=other))
    posting = JobPosting.objects.get()
    assert posting.url == other
    assert posting.description_html == ""
    assert posting.raw_data == {}


def test_invalid_form_keeps_the_import(admin_client: Client, fake_internet: list[str]) -> None:
    admin_client.post(IMPORT_URL, {"url": JOB_URL})
    shown = admin_client.get(FILLED_URL)
    response = admin_client.post(FILLED_URL, form_data(shown.context["form"], title=""))
    assert response.status_code == 200
    assertContains(response, "Read from <strong>jobs.example</strong>")
    assert views.IMPORT_SESSION_KEY in admin_client.session


def test_opening_add_posting_normally_forgets_the_import(
    admin_client: Client, fake_internet: list[str]
) -> None:
    admin_client.post(IMPORT_URL, {"url": JOB_URL})
    response = admin_client.get(CREATE_URL)
    assert response.context["form"]["title"].value() is None
    assert views.IMPORT_SESSION_KEY not in admin_client.session
    assertContains(response, "Import from link")  # the import box is offered instead


def test_add_posting_without_import_ignores_the_import_flag(admin_client: Client) -> None:
    response = admin_client.get(FILLED_URL)  # ?import=1 but nothing in the session
    assert response.status_code == 200
    assert response.context["pending"] is None
    assertContains(response, "Import from link")


# --- When nothing (or not everything) could be read ----------------------------------------


def test_a_blocked_site_opens_the_form_with_the_link(
    admin_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    def blocked(url: str) -> FetchedPage:
        raise FetchError("The site refused the download (error 403).")

    monkeypatch.setattr(services, "fetch_page", blocked)
    response = admin_client.post(IMPORT_URL, {"url": JOB_URL}, follow=True)
    assertContains(response, "The site refused the download (error 403).")
    assert response.context["form"]["url"].value() == JOB_URL
    assert response.context["form"]["title"].value() is None


def test_linkedin_opens_the_form_with_link_and_source(
    admin_client: Client, fake_internet: list[str]
) -> None:
    url = "https://www.linkedin.com/jobs/view/4012345678/"
    response = admin_client.post(IMPORT_URL, {"url": url}, follow=True)
    assertContains(response, "LinkedIn pages aren&#x27;t downloaded")
    assert response.context["form"]["source"].value() == Source.objects.get(name="LinkedIn").pk
    assert fake_internet == []


def test_an_already_saved_job_is_shown_instead(
    admin_client: Client, fake_internet: list[str]
) -> None:
    existing = JobPostingFactory.create(title="Saved before", url=JOB_URL)
    response = admin_client.post(IMPORT_URL, {"url": JOB_URL + "?utm_source=newsletter"})
    assert response.status_code == 200
    assertContains(response, "You already have this job:")
    assertContains(response, f'href="{existing.get_absolute_url()}"')
    assert fake_internet == []
    assert views.IMPORT_SESSION_KEY not in admin_client.session


# --- Entry points -----------------------------------------------------------------------------


def test_inbox_offers_import_from_link(admin_client: Client) -> None:
    assertContains(admin_client.get(reverse("jobs:inbox")), f'href="{IMPORT_URL}"')


def test_edit_page_has_no_import_box(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    response = admin_client.get(reverse("jobs:edit", args=[posting.pk]))
    assertNotContains(response, "Import from link")


def test_import_needs_login(client: Client) -> None:
    response = client.get(IMPORT_URL)
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]

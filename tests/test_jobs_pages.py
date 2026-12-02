"""The posting pages: add (without an application), edit, and the detail page."""

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.applications import services
from organizer.applications.models import Application
from organizer.companies.models import Company
from organizer.jobs.models import JobPosting, TriageStatus
from tests.factories import (
    ApplicationFactory,
    CompanyFactory,
    JobPostingFactory,
    SourceFactory,
    stage,
)

pytestmark = pytest.mark.django_db

CREATE_URL = reverse("jobs:create")


def posting_data(**overrides: Any) -> dict[str, Any]:
    """A valid POST for the posting form (no prefix: it is the only form on the page)."""
    data = {
        "title": "Backend Developer",
        "company_name": "Acme GmbH",
        "source": SourceFactory.create(name="StepStone").pk,
        "salary_currency": "EUR",
        "salary_period": "year",
    }
    data.update(overrides)
    return data


def test_get_absolute_url_is_the_detail_page() -> None:
    posting = JobPostingFactory.create()
    assert posting.get_absolute_url() == f"/postings/{posting.pk}/"


# --- Add -------------------------------------------------------------------------------


def test_create_page_loads(admin_client: Client) -> None:
    CompanyFactory.create(name="Acme GmbH")
    response = admin_client.get(CREATE_URL)
    assert response.status_code == 200
    assertContains(response, '<option value="Acme GmbH">')  # company suggestions
    assert response.context["form"]["source"].value() is not None  # "Manual" pre-selected


# A posting added on its own is "New" (it waits in the inbox) and has no application.
def test_create_posting_without_application(admin_client: Client) -> None:
    response = admin_client.post(CREATE_URL, posting_data())
    posting = JobPosting.objects.get()
    assertRedirects(response, posting.get_absolute_url())
    assert posting.triage_status == TriageStatus.NEW
    assert posting.company == Company.objects.get(name="Acme GmbH")
    assert not Application.objects.exists()


def test_create_with_errors_saves_nothing(admin_client: Client) -> None:
    response = admin_client.post(CREATE_URL, posting_data(title=""))
    assert response.status_code == 200
    assertContains(response, "This field is required.")
    assert not JobPosting.objects.exists()


# --- Edit ------------------------------------------------------------------------------


def test_edit_posting(admin_client: Client) -> None:
    posting = JobPostingFactory.create(title="Old title")
    url = reverse("jobs:edit", args=[posting.pk])
    page = admin_client.get(url)
    assert page.context["form"]["company_name"].value() == posting.company_display
    response = admin_client.post(url, posting_data(title="New title"))
    assertRedirects(response, posting.get_absolute_url())
    posting.refresh_from_db()
    assert posting.title == "New title"


def test_edit_with_errors_shows_the_form_again(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    response = admin_client.post(reverse("jobs:edit", args=[posting.pk]), posting_data(title=""))
    assert response.status_code == 200
    assertContains(response, "Edit posting")


# --- Detail ----------------------------------------------------------------------------


def test_detail_page_shows_the_posting(admin_client: Client) -> None:
    posting = JobPostingFactory.create(
        title="Data Engineer",
        url="https://acme.de/jobs/1",
        description_text="Build pipelines.",
        salary_min=60_000,
    )
    response = admin_client.get(posting.get_absolute_url())
    assertContains(response, "Data Engineer")
    assertContains(response, "Build pipelines.")
    assertContains(response, "60,000 EUR per year")
    assertContains(response, 'href="https://acme.de/jobs/1"')  # "Open job ad"
    assertContains(response, "No application for this job yet.")
    assertNotContains(response, "Possible duplicate")


def test_detail_page_without_description_or_link(admin_client: Client) -> None:
    posting = JobPostingFactory.create(url="", description_text="")
    response = admin_client.get(posting.get_absolute_url())
    assertContains(response, "No description saved.")
    assertNotContains(response, "Open job ad")


def test_detail_page_links_the_application(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    application = services.create_application(
        ApplicationFactory.build(posting=posting, stage=stage("Applied"))
    )
    response = admin_client.get(posting.get_absolute_url())
    assertContains(response, application.get_absolute_url())
    assertContains(response, "Applied")


# Duplicates are listed with what happened to them, e.g. an application's stage.
def test_detail_page_lists_possible_duplicates(admin_client: Client) -> None:
    earlier = JobPostingFactory.create(title="Python Dev", url="https://acme.de/jobs/7")
    services.create_application(ApplicationFactory.build(posting=earlier, stage=stage("Applied")))
    ignored = JobPostingFactory.create(
        url="https://www.acme.de/jobs/7/", triage_status=TriageStatus.IGNORED
    )
    posting = JobPostingFactory.create(url="https://acme.de/jobs/7?utm_source=x")
    response = admin_client.get(posting.get_absolute_url())
    assertContains(response, "Possible duplicate")
    assertContains(response, earlier.get_absolute_url())
    assertContains(response, "Application: Applied")
    assertContains(response, ignored.get_absolute_url())
    assertContains(response, "Ignored")


def test_detail_page_of_missing_posting_is_404(admin_client: Client) -> None:
    assert admin_client.get(reverse("jobs:detail", args=[999])).status_code == 404

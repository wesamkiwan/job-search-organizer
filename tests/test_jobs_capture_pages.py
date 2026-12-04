"""The capture page, the bookmarklet and its Settings page."""

import json
from typing import Any
from urllib.parse import unquote

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertRedirects

from organizer.jobs import views
from organizer.jobs.bookmarklet import bookmarklet_link
from organizer.jobs.models import JobPosting
from tests.factories import JobPostingFactory

CAPTURE_URL = reverse("jobs:capture")
CREATE_URL = reverse("jobs:create")
LINKEDIN_JOB = "https://www.linkedin.com/jobs/view/4012345678/"
JOB_JSON = json.dumps(
    {
        "@type": "JobPosting",
        "title": "Data Engineer",
        "hiringOrganization": {"name": "Acme GmbH"},
        "description": "<p>Full text</p><script>alert(1)</script>",
    }
)


def payload(**changes: Any) -> str:
    return json.dumps({"url": "https://jobs.example/1", "title": "Job", **changes})


# --- The capture page ------------------------------------------------------------------------


def test_capture_page_has_the_form(admin_client: Client) -> None:
    response = admin_client.get(CAPTURE_URL)
    assertContains(response, 'id="capture-form"')
    assertContains(response, "js/capture.js")


def test_capture_opens_the_filled_in_form(admin_client: Client) -> None:
    response = admin_client.post(CAPTURE_URL, {"data": payload(json_ld=[JOB_JSON])})
    assertRedirects(response, f"{CREATE_URL}?import=1")
    form_page = admin_client.get(f"{CREATE_URL}?import=1")
    assertContains(form_page, "Data Engineer")
    html = admin_client.session[views.IMPORT_SESSION_KEY]["extras"]["description_html"]
    assert html == "<p>Full text</p>"  # cleaned: no script
    assert not JobPosting.objects.exists()


def test_capture_shows_a_saved_job(admin_client: Client) -> None:
    existing = JobPostingFactory.create(url=LINKEDIN_JOB)
    response = admin_client.post(CAPTURE_URL, {"data": payload(url=LINKEDIN_JOB)})
    assertContains(response, "You already have this job:")
    assertContains(response, existing.get_absolute_url())


def test_capture_explains_unusable_data(admin_client: Client) -> None:
    assertContains(admin_client.post(CAPTURE_URL, {"data": "x"}), "be read.")


def test_capture_needs_login(client: Client) -> None:
    response = client.post(CAPTURE_URL, {"data": payload()})
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]


@pytest.mark.django_db
def test_capture_needs_the_csrf_token(admin_user: Any) -> None:
    client = Client(enforce_csrf_checks=True)  # the test client normally skips this check
    client.force_login(admin_user)
    assert client.post(CAPTURE_URL, {"data": payload()}).status_code == 403


# --- The bookmarklet and its Settings page ------------------------------------------------------


def test_bookmarklet_link() -> None:
    link = bookmarklet_link("http://localhost:8000/postings/capture/")
    assert link.startswith("javascript:")
    assert not set(link) & set(" \n\"'<>")  # safe inside href="..."
    code = unquote(link)
    assert '"http://localhost:8000/postings/capture/#"' in code
    assert "__CAPTURE_URL__" not in code


def test_settings_page_offers_the_bookmarklet(admin_client: Client) -> None:
    response = admin_client.get(reverse("bookmarklet:settings"))
    assertContains(response, 'href="javascript:')
    assert "http://testserver/postings/capture/#" in unquote(response.context["bookmarklet"])

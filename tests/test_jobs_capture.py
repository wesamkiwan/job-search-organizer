"""The bookmarklet: reading what it sends (no pages)."""

import json
from typing import Any

import pytest
from django.urls import reverse

from organizer.jobs import services
from organizer.jobs.importing.capture import (
    MAX_SELECTION,
    CapturedPage,
    CaptureError,
    extract_capture,
    parse_capture,
)
from organizer.sources.models import Source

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


# --- parse_capture ---------------------------------------------------------------------------


def test_parse_capture() -> None:
    page = parse_capture(
        payload(title=" A \n job ", meta={"og:title": "A"}, json_ld=["{}"], selection=" text ")
    )
    assert page == CapturedPage(
        "https://jobs.example/1", "A job", {"og:title": "A"}, ["{}"], "text"
    )


@pytest.mark.parametrize("text", ["", "nonsense", "[]", "[" * 100_000])
def test_unreadable_data_is_refused(text: str) -> None:
    with pytest.raises(CaptureError, match="couldn't be read"):
        parse_capture(text)


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "javascript:alert(1)",
        "file:///C:/x",
        "edge://settings",
        "https://a.de/" + "x" * 2000,
    ],
)
def test_only_normal_links_are_accepted(url: str | None) -> None:
    with pytest.raises(CaptureError, match="normal link"):
        parse_capture(payload(url=url))


def test_wrong_types_become_empty() -> None:
    page = parse_capture(payload(title=5, meta=["x"], json_ld="x", selection={"a": 1}))
    assert page == CapturedPage("https://jobs.example/1")


def test_text_is_made_storable_and_cut() -> None:
    page = parse_capture(payload(title="a\x00b\ud83d", selection="x" * (MAX_SELECTION + 5)))
    assert page.title == "ab"
    assert len(page.selection) == MAX_SELECTION


# --- extract_capture -------------------------------------------------------------------------


def test_json_ld_beats_the_selected_text() -> None:
    page = CapturedPage("https://jobs.example/1", json_ld=[JOB_JSON], selection="one word")
    posting = extract_capture(page)
    assert (posting.title, posting.found_via) == ("Data Engineer", "json-ld")
    assert posting.description_text == ""
    assert "Full text" in posting.description_html


def test_selected_text_beats_the_meta_description() -> None:
    page = CapturedPage(
        "https://jobs.example/1", "Analyst", {"description": "Short."}, selection="The whole ad"
    )
    posting = extract_capture(page)
    assert (posting.title, posting.description_text) == ("Analyst", "The whole ad")


@pytest.mark.parametrize(
    ("tab", "title", "company"),
    [
        ("Python Developer | Acme GmbH | LinkedIn", "Python Developer", "Acme GmbH"),
        ("(3) Dev | Remote | Acme | LinkedIn", "Dev | Remote", "Acme"),
        ("python Jobs | LinkedIn", "", ""),
        ("LinkedIn", "", ""),
    ],
)
def test_linkedin_tab_title(tab: str, title: str, company: str) -> None:
    posting = extract_capture(CapturedPage(LINKEDIN_JOB, tab, {"description": "About LinkedIn"}))
    assert (posting.title, posting.company_name) == (title, company)
    assert posting.description_text == ""


@pytest.mark.parametrize(
    "url",
    [
        "https://de.indeed.com/jobs?q=python&vjk=01d66ecab9a4a415",
        "https://www.linkedin.com/jobs/search/?currentJobId=4012345678",
    ],
)
def test_search_pages_use_the_links_and_the_selected_text(url: str) -> None:
    page = CapturedPage(url, "100 python jobs", json_ld=[JOB_JSON], selection="The ad")
    posting = extract_capture(page)
    assert (posting.title, posting.description_text, posting.found_via) == ("", "The ad", "page")

    page.job_title, page.company = "Dev", "Acme"
    posting = extract_capture(page)
    assert (posting.title, posting.company_name) == ("Dev", "Acme")


def test_linkedin_links_help_when_the_tab_title_does_not() -> None:
    page = CapturedPage(LINKEDIN_JOB, "LinkedIn", job_title="Dev", company="Acme")
    posting = extract_capture(page)
    assert (posting.title, posting.company_name) == ("Dev", "Acme")


# --- prepare_capture -------------------------------------------------------------------------


@pytest.mark.django_db
def test_prepare_capture_from_linkedin() -> None:
    page = CapturedPage(LINKEDIN_JOB + "?trk=x", "Dev | Acme | LinkedIn", selection="The ad")
    result = services.prepare_capture(page)
    assert (result.outcome, result.filled) == ("ready", 3)
    assert result.initial == {
        "url": "https://linkedin.com/jobs/view/4012345678",
        "source": Source.objects.get(name="LinkedIn").pk,
        "title": "Dev",
        "company_name": "Acme",
        "description_text": "The ad",
    }
    assert result.extras["raw_data"]["found_via"] == "page"


@pytest.mark.django_db
@pytest.mark.parametrize("selection", ["", "The ad"])
def test_prepare_capture_without_a_title(selection: str) -> None:
    page = CapturedPage(LINKEDIN_JOB, "LinkedIn", selection=selection)
    result = services.prepare_capture(page)
    assert result.outcome == "not_fetched"
    assert "job title couldn't be read" in result.message
    assert result.initial.get("description_text", "") == selection

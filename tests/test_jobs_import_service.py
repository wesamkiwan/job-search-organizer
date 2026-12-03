"""prepare_import(): from a link to filled-in form values (with a fake download)."""

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from organizer.jobs import services
from organizer.jobs.importing.fetch import FetchedPage, FetchError
from organizer.jobs.models import JobPosting
from organizer.sources.models import Source
from tests.factories import CompanyFactory, JobPostingFactory, SourceFactory

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).parent / "fixtures" / "importing"
JOB_BOARD_HTML = (FIXTURES / "job_board.html").read_text(encoding="utf-8")


class serve:  # noqa: N801 (used like a function: fetch=serve(html))
    """A fake fetch_page() that "downloads" this HTML and remembers what was asked.

    An object with __call__ can be called like a function, and it can keep state
    (self.calls) between calls.
    """

    def __init__(self, html: str) -> None:
        self.html = html
        self.calls: list[str] = []

    def __call__(self, url: str) -> FetchedPage:
        self.calls.append(url)
        return FetchedPage(url=url + "#final", html=self.html)


def refuse(message: str) -> Callable[[str], FetchedPage]:
    def fake_fetch(url: str) -> FetchedPage:
        raise FetchError(message)

    return fake_fetch


# --- A successful import -------------------------------------------------------------------


def test_a_job_page_becomes_form_values() -> None:
    path = "/stellenangebote--Python-Developer-Hamburg-Nordlicht--12345678-inline.html"
    result = services.prepare_import(
        f"  https://www.stepstone.de{path}?suchbegriff=python  ", fetch=serve(JOB_BOARD_HTML)
    )
    url = f"https://stepstone.de{path}"  # the clean link: no www., no search terms

    assert result.outcome == "ready"
    assert result.host == "stepstone.de"
    assert result.message == ""
    stepstone = Source.objects.get(name="StepStone")  # matched by its website
    assert result.initial == {
        "url": url,
        "source": stepstone.pk,
        "title": "Python Developer (m/w/d)",
        "company_name": "Nordlicht Software GmbH",
        "city": "Hamburg",
        "employment_type": "full_time",
        "contract_type": "fixed_term",
        "salary_min": 55000,
        "salary_max": 70000,
        "salary_currency": "EUR",
        "salary_period": "year",
        "description_text": result.initial["description_text"],
    }
    assert result.filled == 10  # every value above except url and source
    assert "• APIs mit Django & FastAPI bauen" in result.initial["description_text"]

    extras = result.extras
    assert extras["description_html"].startswith("<p>Wir suchen dich!</p>")
    assert "<script" not in extras["description_html"]  # cleaned before it is kept
    assert "onclick" not in extras["description_html"]
    assert extras["date_posted"] == "2026-11-28"
    assert extras["valid_through"] == "2026-12-31"
    assert (extras["postal_code"], extras["country"], extras["posting_language"]) == (
        "20457",
        "DE",
        "de",
    )
    raw = extras["raw_data"]
    assert raw["imported_from"] == url
    assert raw["final_url"] == url + "#final"
    assert raw["found_via"] == "json-ld"
    assert raw["json_ld"]["identifier"]["value"] == "12345678"
    assert "imported_at" in raw


def test_a_search_page_link_imports_the_job_page_itself() -> None:
    fake = serve(JOB_BOARD_HTML)
    search = "https://de.indeed.com/jobs?q=data+engineer&l=&vjk=01d66ecab9a4a415"
    result = services.prepare_import(search, fetch=fake)
    job_page = "https://de.indeed.com/viewjob?jk=01d66ecab9a4a415"
    assert fake.calls == [job_page]
    assert result.url == job_page
    assert result.initial["url"] == job_page
    assert result.host == "de.indeed.com"


def test_an_existing_company_is_recognised() -> None:
    CompanyFactory.create(name="Acme GmbH")  # a different company (listed first: A-Z)
    CompanyFactory.create(name="NORDLICHT SOFTWARE AG")  # same company, other legal form
    result = services.prepare_import("https://jobs.example/1", fetch=serve(JOB_BOARD_HTML))
    assert result.initial["company_name"] == "NORDLICHT SOFTWARE AG"


def test_meta_tags_only_fill_title_and_text() -> None:
    html = (
        '<html><head><meta property="og:title" content="Data Analyst">'
        '<meta name="description" content="In Munich."></head></html>'
    )
    result = services.prepare_import("https://careers.acme.example/7", fetch=serve(html))
    assert result.outcome == "ready"
    assert result.initial["title"] == "Data Analyst"
    assert result.initial["description_text"] == "In Munich."
    assert result.filled == 2
    assert result.extras["description_html"] == ""
    assert result.extras["date_posted"] == ""


# --- Sources ----------------------------------------------------------------------------------


def test_unknown_sites_get_the_company_website_source() -> None:
    result = services.prepare_import("https://careers.acme.example/7", fetch=serve(JOB_BOARD_HTML))
    assert result.initial["source"] == Source.objects.get(name="Company website").pk


def test_subdomains_match_the_source_website() -> None:
    xing = SourceFactory.create(name="Xing", website="https://www.xing.com")
    assert services.guess_source("jobs.xing.com") == xing
    assert services.guess_source("xing.com") == xing
    assert services.guess_source("notxing.com") == Source.objects.get(name="Company website")


def test_disabled_sources_are_not_guessed() -> None:
    Source.objects.filter(name__in=["StepStone", "Company website"]).update(is_enabled=False)
    assert services.guess_source("stepstone.de") is None
    result = services.prepare_import("https://stepstone.de/x", fetch=serve(JOB_BOARD_HTML))
    assert "source" not in result.initial


# --- Not downloaded --------------------------------------------------------------------------


def test_linkedin_is_never_downloaded() -> None:
    fake = serve(JOB_BOARD_HTML)
    url = "https://de.linkedin.com/jobs/view/python-developer-at-acme-4012345678"
    result = services.prepare_import(url, fetch=fake)
    assert result.outcome == "not_fetched"
    assert fake.calls == []
    assert "LinkedIn pages aren't downloaded" in result.message
    linkedin = Source.objects.get(name="LinkedIn")
    clean = "https://linkedin.com/jobs/view/4012345678"
    assert result.initial == {"url": clean, "source": linkedin.pk}


def test_a_download_error_keeps_link_and_source() -> None:
    result = services.prepare_import("https://stepstone.de/x", fetch=refuse("The site refused."))
    assert result.outcome == "not_fetched"
    assert (
        result.message == "The site refused. The link is filled in: please add the rest yourself."
    )
    assert result.initial["url"] == "https://stepstone.de/x"
    assert result.extras == {}


def test_a_page_without_job_details() -> None:
    result = services.prepare_import("https://jobs.example/", fetch=serve("<html></html>"))
    assert result.outcome == "not_fetched"
    assert "No job details" in result.message
    assert result.filled == 0


# --- Already saved -------------------------------------------------------------------------


def test_the_same_job_id_is_not_downloaded_again() -> None:
    existing = JobPostingFactory.create(url="https://www.linkedin.com/jobs/view/4012345678/")
    fake = serve(JOB_BOARD_HTML)
    result = services.prepare_import(
        "https://de.linkedin.com/jobs/view/python-dev-at-acme-4012345678?trk=abc", fetch=fake
    )
    assert result.outcome == "duplicate"
    assert result.existing == existing
    assert fake.calls == []


def test_the_same_clean_link_is_not_downloaded_again() -> None:
    existing = JobPostingFactory.create(url="https://careers.acme.example/jobs/7")
    result = services.prepare_import(
        "http://careers.acme.example/jobs/7/?utm_source=mail", fetch=serve(JOB_BOARD_HTML)
    )
    assert result.outcome == "duplicate"
    assert result.existing == existing


def test_already_saved_needs_a_signal() -> None:
    JobPostingFactory.create(url="")
    assert services._already_saved("", "") is None


# --- Applying the extras when saving -------------------------------------------------------


def test_apply_import_extras() -> None:
    posting = JobPosting(title="X")
    extras = {
        "description_html": "<p>Hi</p>",
        "date_posted": "2026-11-28",
        "valid_through": "",
        "postal_code": "20457",
        "location_text": "20457 Hamburg",
        "country": "",
        "posting_language": "de",
        "raw_data": {"found_via": "json-ld"},
    }
    services.apply_import_extras(posting, extras, keep_html=True)
    assert posting.description_html == "<p>Hi</p>"
    assert posting.date_posted == date(2026, 11, 28)
    assert posting.valid_through is None
    assert (posting.postal_code, posting.location_text) == ("20457", "20457 Hamburg")
    assert posting.country == "DE"  # empty value: the model default stays
    assert posting.posting_language == "de"
    assert posting.raw_data == {"found_via": "json-ld"}


def test_apply_import_extras_without_html() -> None:
    posting = JobPosting(title="X")
    services.apply_import_extras(posting, {"description_html": "<p>Hi</p>"}, keep_html=False)
    assert posting.description_html == ""
    assert posting.raw_data == {}

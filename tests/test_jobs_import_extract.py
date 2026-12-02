"""Reading a job posting from a page's HTML (jobs/importing/extract.py). No database."""

from datetime import date
from pathlib import Path

import pytest

from organizer.jobs.importing.extract import extract_posting

FIXTURES = Path(__file__).parent / "fixtures" / "importing"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def page(json_ld: str = "", head: str = "", lang: str = "de") -> str:
    """A small page with one JSON-LD block (if given) and extra <head> content."""
    script = f'<script type="application/ld+json">{json_ld}</script>' if json_ld else ""
    return f'<html lang="{lang}"><head>{head}{script}</head><body></body></html>'


# --- A full posting ---------------------------------------------------------------------


def test_reads_every_field_from_a_job_board_page() -> None:
    posting = extract_posting(read_fixture("job_board.html"))
    assert posting.found_via == "json-ld"
    assert posting.title == "Python Developer (m/w/d)"
    assert posting.company_name == "Nordlicht Software GmbH"
    assert posting.city == "Hamburg"
    assert posting.postal_code == "20457"
    assert posting.country == "DE"
    assert posting.location_text == "20457 Hamburg Hamburg"
    assert posting.remote_type == ""
    assert posting.employment_type == "full_time"
    assert posting.contract_type == "fixed_term"  # TEMPORARY
    assert (posting.salary_min, posting.salary_max) == (55000, 70000)
    assert (posting.salary_currency, posting.salary_period) == ("EUR", "year")
    assert posting.date_posted == date(2026, 11, 28)
    assert posting.valid_through == date(2026, 12, 31)
    assert posting.posting_language == "de"
    # The description stays HTML (unsafe parts included): sanitize.py cleans it later.
    assert "<li>APIs mit Django &amp; FastAPI bauen</li>" in posting.description_html
    assert "<script>" in posting.description_html
    # raw: the JSON-LD object and the meta tags, unchanged.
    assert posting.raw["json_ld"]["identifier"]["value"] == "12345678"
    assert posting.raw["meta"]["og:site_name"] == "Jobbörse"


def test_finds_the_job_in_graph_skipping_broken_blocks() -> None:
    posting = extract_posting(read_fixture("careers_graph.html"))
    assert posting.found_via == "json-ld"
    assert posting.title == "Junior Data Engineer"  # "name" when there is no "title"
    assert posting.company_name == "Lindenhof Energy GmbH"  # a plain string
    assert posting.city == "Berlin"  # address as text: "Berlin, Germany"
    assert posting.remote_type == "remote"  # TELECOMMUTE
    assert posting.employment_type == "part_time"
    assert (posting.salary_min, posting.salary_max) == (25, 25)
    assert (posting.salary_currency, posting.salary_period) == ("USD", "hour")
    assert posting.description_html == "<p>Join our data team.</p>"  # escaped twice
    assert posting.posting_language == "en"


# --- Variants of single fields -------------------------------------------------------------


@pytest.mark.parametrize(
    ("employment", "expected"),
    [
        ('"INTERN"', "internship"),
        ('"contractor"', "freelance"),
        ('"full-time"', "full_time"),
        ('["PER_DIEM", "PART_TIME", "FULL_TIME"]', "part_time"),  # the first one we know
        ('"VOLUNTEER"', ""),
    ],
)
def test_employment_types(employment: str, expected: str) -> None:
    html = page(f'{{"@type": "JobPosting", "title": "X", "employmentType": {employment}}}')
    assert extract_posting(html).employment_type == expected


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        # A single number instead of a range, unit next to the value.
        ('{"currency": "EUR", "value": 4000, "unitText": "MONTH"}', (4000, 4000, "month")),
        # Range given the wrong way round.
        (
            '{"value": {"minValue": 70000, "maxValue": 50000, "unitText": "YEAR"}}',
            (50000, 70000, "year"),
        ),
        # Only a minimum.
        ('{"value": {"minValue": "48000", "unitText": "YEAR"}}', (48000, None, "year")),
        # Per week can't be stored: no salary at all, rather than a wrong one.
        ('{"value": {"value": 900, "unitText": "WEEK"}}', (None, None, "")),
        # Not a number, zero, or missing.
        ('{"value": {"value": "negotiable", "unitText": "YEAR"}}', (None, None, "")),
        ('{"value": {"value": 0, "unitText": "YEAR"}}', (None, None, "")),
        ('{"value": true, "unitText": "YEAR"}', (None, None, "")),
        ('"55000 EUR"', (None, None, "")),
    ],
)
def test_salaries(salary: str, expected: tuple[int | None, int | None, str]) -> None:
    html = page(f'{{"@type": "JobPosting", "title": "X", "baseSalary": {salary}}}')
    posting = extract_posting(html)
    assert (posting.salary_min, posting.salary_max, posting.salary_period) == expected


def test_unknown_currency_is_left_empty() -> None:
    salary = '{"currency": "JPY", "value": {"value": 5000000, "unitText": "YEAR"}}'
    posting = extract_posting(page(f'{{"@type": "JobPosting", "baseSalary": {salary}}}'))
    assert posting.salary_min == 5000000
    assert posting.salary_currency == ""


@pytest.mark.parametrize(
    ("location", "city", "country"),
    [
        (
            '{"address": {"addressLocality": "Köln", "addressCountry": {"name": "de"}}}',
            "Köln",
            "DE",
        ),
        ('{"address": {"addressLocality": "Wien", "addressCountry": "Österreich"}}', "Wien", "AT"),
        ('{"address": {"addressLocality": "Paris", "addressCountry": "France"}}', "Paris", ""),
        ('[{"address": [{"addressLocality": "Bonn"}]}]', "Bonn", ""),
        ('{"addressLocality": "Kiel"}', "Kiel", ""),  # address fields on the place itself
        ("[]", "", ""),
        ('"Somewhere"', "", ""),
        ('{"address": []}', "", ""),
        ('{"address": 42}', "", ""),
    ],
)
def test_locations(location: str, city: str, country: str) -> None:
    posting = extract_posting(page(f'{{"@type": "JobPosting", "jobLocation": {location}}}'))
    assert (posting.city, posting.country) == (city, country)


@pytest.mark.parametrize(
    ("organization", "name"),
    [
        ('[{"name": "First AG"}, {"name": "Second AG"}]', "First AG"),
        ("[]", ""),
        ('{"name": "Tom &amp; Jerry   GmbH"}', "Tom & Jerry GmbH"),  # entities, spaces
    ],
)
def test_company_names(organization: str, name: str) -> None:
    html = page(f'{{"@type": "JobPosting", "hiringOrganization": {organization}}}')
    assert extract_posting(html).company_name == name


def test_bad_dates_are_left_empty() -> None:
    html = page('{"@type": "JobPosting", "datePosted": "yesterday", "validThrough": 2026}')
    posting = extract_posting(html)
    assert (posting.date_posted, posting.valid_through) == (None, None)


def test_apply_until_before_posted_is_dropped() -> None:
    html = page('{"@type": "JobPosting", "datePosted": "2026-11-28", "validThrough": "2026-01-01"}')
    posting = extract_posting(html)
    assert posting.date_posted == date(2026, 11, 28)
    assert posting.valid_through is None


def test_long_texts_are_cut_to_the_field_length() -> None:
    long = "x" * 500
    html = page(f'{{"@type": "JobPosting", "title": "{long}", "hiringOrganization": "{long}"}}')
    posting = extract_posting(html)
    assert len(posting.title) == 200
    assert len(posting.company_name) == 200


def test_deeply_nested_objects_are_not_searched_forever() -> None:
    nested = '{"@type": "JobPosting", "title": "Deep"}'
    for _ in range(10):
        nested = f'{{"wrapper": {nested}}}'
    assert extract_posting(page(nested)).found_via == ""


def test_json_ld_without_a_job_posting_falls_back_to_meta() -> None:
    html = page(
        '{"@type": "Organization", "name": "Acme"}',
        head='<meta property="og:title" content="Backend Engineer">',
    )
    posting = extract_posting(html)
    assert posting.found_via == "meta"
    assert posting.title == "Backend Engineer"


def test_non_string_description_is_ignored() -> None:
    html = page('{"@type": "JobPosting", "description": {"text": "?"}}')
    assert extract_posting(html).description_html == ""


# --- Meta-tag fallback -----------------------------------------------------------------------


def test_meta_tags_when_there_is_no_json_ld() -> None:
    head = (
        "<title>Ignored when og:title exists</title>"
        '<meta property="og:title" content="Data Analyst &amp; BI">'
        '<meta name="description" content="Analyse data in Munich.">'
    )
    posting = extract_posting(page(head=head, lang="fr"))
    assert posting.found_via == "meta"
    assert posting.title == "Data Analyst & BI"
    assert posting.description_text == "Analyse data in Munich."
    assert posting.description_html == ""
    assert posting.posting_language == "other"
    # The parser already decodes entities in attribute values ("&amp;" -> "&").
    meta = {"og:title": "Data Analyst & BI", "description": "Analyse data in Munich."}
    assert posting.raw == {"meta": meta}


def test_title_tag_is_the_last_fallback() -> None:
    posting = extract_posting(page(head="<title>  Werkstudent   Marketing </title>"))
    assert posting.title == "Werkstudent Marketing"
    assert posting.description_text == ""


def test_a_page_without_anything_useful() -> None:
    posting = extract_posting("<html><body><p>Hello</p></body></html>")
    assert posting.found_via == ""
    assert posting.title == ""
    assert posting.raw == {}
    assert posting.posting_language == ""

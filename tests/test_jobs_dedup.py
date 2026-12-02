"""The duplicate signals (organizer/jobs/dedup.py): plain functions, no database needed."""

import pytest

from organizer.jobs.dedup import (
    canonicalize_url,
    fingerprint,
    identify_posting,
    is_url_derived,
    normalize_company,
    normalize_text,
    normalize_title,
)

# --- canonicalize_url: general clean-up --------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # Lower-case host, no "www.", https, no trailing slash, no #fragment.
        ("https://www.Acme.de/Jobs/123/", "https://acme.de/Jobs/123"),
        ("http://acme.de/jobs/123#apply", "https://acme.de/jobs/123"),
        ("https://acme.de:443/jobs", "https://acme.de/jobs"),
        ("https://acme.de", "https://acme.de/"),
        # Tracking parameters go, the rest is kept and sorted.
        (
            "https://acme.de/job?utm_source=x&id=7&UTM_Campaign=y&gclid=z",
            "https://acme.de/job?id=7",
        ),
        ("https://acme.de/job?b=2&a=1&ref=mail", "https://acme.de/job?a=1&b=2"),
        ("  https://acme.de/job  ", "https://acme.de/job"),
    ],
)
def test_general_clean_up(url: str, expected: str) -> None:
    result = canonicalize_url(url)
    assert result.url == expected
    assert result.external_id == ""  # unknown site: no job id


# Not a web link: kept (trimmed) as it is, nothing to recognise.
@pytest.mark.parametrize("url", ["", "   ", "mailto:jobs@acme.de", "acme.de/jobs", "https://"])
def test_non_web_links_are_returned_trimmed(url: str) -> None:
    assert canonicalize_url(url).url == url.strip()
    assert canonicalize_url(url).external_id == ""


# --- canonicalize_url: site rules --------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/4012345678/",
        "https://de.linkedin.com/jobs/view/4012345678?trk=public_jobs&refId=abc",
        "https://www.linkedin.com/jobs/view/python-developer-at-acme-gmbh-4012345678",
        "https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=x",
        "https://www.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=python",
        "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4012345678",
    ],
)
def test_linkedin_links_become_one_job_page(url: str) -> None:
    result = canonicalize_url(url)
    assert result.url == "https://linkedin.com/jobs/view/4012345678"
    assert result.external_id == "linkedin:4012345678"


def test_linkedin_page_without_job_falls_back_to_general_clean_up() -> None:
    result = canonicalize_url("https://www.linkedin.com/company/acme/?trk=x")
    assert result.url == "https://linkedin.com/company/acme"
    assert result.external_id == ""


def test_stepstone_job_link_drops_the_whole_query() -> None:
    url = (
        "https://www.stepstone.de/stellenangebote--Python-Developer-Hamburg-Acme-GmbH"
        "--12345678-inline.html?rltr=2_2_25_seorl_m_0_0&suid=abc#apply"
    )
    result = canonicalize_url(url)
    assert result.url == (
        "https://stepstone.de/stellenangebote--Python-Developer-Hamburg-Acme-GmbH"
        "--12345678-inline.html"
    )
    assert result.external_id == "stepstone:12345678"


def test_stepstone_search_page_has_no_job_id() -> None:
    result = canonicalize_url("https://www.stepstone.de/jobs/python/in-hamburg?radius=30")
    assert result.url == "https://stepstone.de/jobs/python/in-hamburg?radius=30"
    assert result.external_id == ""


@pytest.mark.parametrize(
    "url",
    [
        "https://de.indeed.com/viewjob?jk=0123456789abcdef&from=serp&vjs=3",
        "https://de.indeed.com/rc/clk?jk=0123456789abcdef&fccid=x",
        "https://de.indeed.com/jobs?q=python&l=Hamburg&vjk=0123456789abcdef",
    ],
)
def test_indeed_links_become_one_job_page(url: str) -> None:
    result = canonicalize_url(url)
    assert result.url == "https://de.indeed.com/viewjob?jk=0123456789abcdef"
    assert result.external_id == "indeed:0123456789abcdef"


def test_indeed_link_with_odd_job_key_is_not_trusted() -> None:
    assert canonicalize_url("https://de.indeed.com/viewjob?jk=nope").external_id == ""


# A look-alike domain is not the real site.
def test_lookalike_domain_gets_no_site_rule() -> None:
    assert canonicalize_url("https://notlinkedin.com/jobs/view/4012345678").external_id == ""


def test_is_url_derived() -> None:
    assert is_url_derived("linkedin:4012345678")
    assert not is_url_derived("ba-12345")  # e.g. from an API adapter later
    assert not is_url_derived("")


# --- Normalising -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Müller & Söhne", "mueller soehne"),
        ("Straße", "strasse"),
        ("Café-Bar", "cafe bar"),
        ("  Node.js   Entwickler ", "nodejs entwickler"),
        ("", ""),
    ],
)
def test_normalize_text(text: str, expected: str) -> None:
    assert normalize_text(text) == expected


@pytest.mark.parametrize(
    "title",
    [
        "Python Developer (m/w/d)",
        "Python Developer (w/m/d)",
        "PYTHON DEVELOPER (m/f/x)",
        "Python Developer (all genders)",
        "Python Developer m/w/d",
        "Python-Developer (M|W|D)",
        "Python Developer (gn*)",
    ],
)
def test_normalize_title_drops_gender_notes(title: str) -> None:
    assert normalize_title(title) == "python developer"


@pytest.mark.parametrize(
    "name", ["Acme GmbH", "ACME AG", "Acme GmbH & Co. KG", "Acme UG (haftungsbeschränkt)", "acme"]
)
def test_normalize_company_drops_legal_forms(name: str) -> None:
    assert normalize_company(name) == "acme"


# --- Fingerprint -------------------------------------------------------------------------


def test_same_job_written_differently_has_the_same_fingerprint() -> None:
    first = fingerprint("Acme GmbH", "Python Developer (m/w/d)", "München")
    second = fingerprint("ACME AG", "python developer (w/m/d)", "Muenchen")
    assert first == second
    assert len(first) == 64  # SHA-256 as hexadecimal text


def test_different_city_or_title_changes_the_fingerprint() -> None:
    base = fingerprint("Acme", "Python Developer", "Hamburg")
    assert fingerprint("Acme", "Python Developer", "Berlin") != base
    assert fingerprint("Acme", "Java Developer", "Hamburg") != base


def test_remote_job_without_city_uses_remote_as_place() -> None:
    remote = fingerprint("Acme", "Python Developer", "", remote=True)
    assert remote == fingerprint("Acme", "Python Developer", "Remote")
    assert remote != fingerprint("Acme", "Python Developer", "")  # place unknown
    # A city wins over the remote flag.
    assert fingerprint("Acme", "Dev", "Hamburg", remote=True) == fingerprint(
        "Acme", "Dev", "Hamburg"
    )


@pytest.mark.parametrize(
    ("company", "title"), [("", "Python Developer"), ("GmbH", "Dev"), ("Acme", "(m/w/d)")]
)
def test_no_fingerprint_without_company_or_title(company: str, title: str) -> None:
    assert fingerprint(company, title, "Hamburg") == ""


def test_identify_posting_combines_all_three() -> None:
    identity = identify_posting(
        url="https://www.linkedin.com/jobs/view/4012345678/",
        company="Acme",
        title="Python Developer",
        city="Hamburg",
        remote=False,
    )
    assert identity.canonical_url == "https://linkedin.com/jobs/view/4012345678"
    assert identity.external_id == "linkedin:4012345678"
    assert identity.fingerprint == fingerprint("Acme", "Python Developer", "Hamburg")

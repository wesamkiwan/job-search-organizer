"""Write operations for job postings: the rules live here, not in the views."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from django.db.models import Q
from django.utils import timezone

from organizer.companies.models import Company
from organizer.sources.models import Source

from .dedup import canonicalize_url, normalize_company
from .importing.capture import CapturedPage, extract_capture
from .importing.extract import ExtractedPosting, extract_posting
from .importing.fetch import FetchedPage, FetchError, fetch_page
from .importing.sanitize import html_to_text, sanitize_html
from .models import JobPosting, TriageStatus

# What you can set by hand. "Applied" is set by the applications app when an application
# is created (and its stage decides between "saved" and "applied" afterwards).
MANUAL_STATUSES = (TriageStatus.NEW, TriageStatus.SAVED, TriageStatus.IGNORED)


class TriageError(Exception):
    """A triage change that isn't allowed; the message is shown to the user."""


def triage(posting: JobPosting, status: str) -> str:
    """Set the posting's triage status. Returns the status it had before (for "Undo")."""
    if status not in MANUAL_STATUSES:
        raise TriageError("“Applied” is set by adding an application.")
    # application__isnull=False: "has an application". A query instead of
    # posting.application, so the jobs app doesn't need to know the Application model.
    if JobPosting.objects.filter(pk=posting.pk, application__isnull=False).exists():
        raise TriageError("This posting has an application: its stage decides the status.")
    previous = posting.triage_status
    if status != previous:
        posting.triage_status = status
        # update_fields: only these columns (save() then skips the duplicate signals).
        posting.save(update_fields=("triage_status", "updated_at"))
    return previous


# --- Import from a link or with the bookmarklet (Phase 5) ------------------------------------

COMPANY_WEBSITE_SOURCE = "Company website"  # created by sources migration 0003


@dataclass
class ImportResult:
    """What prepare_import() or prepare_capture() found out. Only plain values (str, int,
    dict), so the view can keep `initial` and `extras` in the session until you save the form.

    outcome:
      "ready"       the page was read: `initial` holds the filled-in form values
      "not_fetched" not downloaded, or no job title found (`message` says why); `initial` still
                    has the link and the source, so you can fill in the rest
      "duplicate"   this link is already saved: `existing`
    """

    outcome: str
    url: str
    host: str = ""
    message: str = ""
    initial: dict[str, Any] = field(default_factory=dict)  # PostingForm initial values
    extras: dict[str, Any] = field(default_factory=dict)  # values the form doesn't show
    filled: int = 0  # how many form fields were filled from the page
    existing: JobPosting | None = None


def prepare_import(url: str, *, fetch: Callable[[str], FetchedPage] | None = None) -> ImportResult:
    """Read a job ad from its link, for the "Add posting" form. Saves NOTHING.

    1. Is the link already saved (same job id, or same link without tracking)? Then the
       page isn't downloaded at all.
    2. LinkedIn isn't downloaded (its terms forbid it, ADR 0003): link + source only.
    3. Download the page (fetch.py), read it (extract.py), clean the description
       (sanitize.py), and turn the result into form values.

    fetch: tests pass a fake download function. (Looked up when called, not as the default
    value: defaults are evaluated once, so monkeypatching fetch_page wouldn't reach it.)
    """
    fetch = fetch or fetch_page
    result = _start_import(url)
    if result.outcome == "duplicate":
        return result
    host = result.host
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        result.message = (
            "LinkedIn pages aren't downloaded (LinkedIn doesn't allow apps to). "
            "The link and source are filled in: please add the rest yourself."
        )
        return result
    try:
        page = fetch(result.url)
    except FetchError as error:
        result.message = f"{error} The link is filled in: please add the rest yourself."
        return result

    extracted = extract_posting(page.html)
    if not extracted.found_via:
        result.message = "No job details were found on this page: please fill in the form."
        return result
    _fill_in(result, extracted, page.url)
    return result


def prepare_capture(page: CapturedPage) -> ImportResult:
    """Like prepare_import(), but for the page the bookmarklet read in your browser, so
    nothing is downloaded. Saves NOTHING either."""
    result = _start_import(page.url)
    if result.outcome == "duplicate":
        return result
    extracted = extract_capture(page)
    if extracted.found_via:
        _fill_in(result, extracted, page.url)
    if not extracted.title:
        result.outcome = "not_fetched"
        result.message = (
            "The job title couldn't be read from this page: please add what is missing. "
            "It works best when the job is open on its own page, not beside a list of results."
        )
    return result


def _start_import(url: str) -> ImportResult:
    """What the link alone tells: already saved ("duplicate")? Else the link and source."""
    url = url.strip()
    canonical = canonicalize_url(url)
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if existing := _already_saved(canonical.url, canonical.external_id):
        return ImportResult("duplicate", url, host, existing=existing)
    # A known job site with a job id: use the job's own page. A search page with the job
    # in a side panel (Indeed ?vjk=..., LinkedIn ?currentJobId=...) would only give the
    # list of results, and the clean link is the better one to keep anyway.
    if canonical.external_id:
        url = canonical.url

    result = ImportResult("not_fetched", url, host, initial={"url": url})
    if source := guess_source(host):
        result.initial["source"] = source.pk
    return result


def guess_source(host: str) -> Source | None:
    """The enabled source whose website is this host (or a parent domain of it), else the
    "Company website" source. "de.linkedin.com" matches the website linkedin.com."""
    for source in Source.objects.filter(is_enabled=True).exclude(website=""):
        site = (urlsplit(source.website).hostname or "").removeprefix("www.")
        if site and host and (host == site or host.endswith("." + site)):
            return source
    return Source.objects.filter(is_enabled=True, name=COMPANY_WEBSITE_SOURCE).first()


def apply_import_extras(posting: JobPosting, extras: dict[str, Any], *, keep_html: bool) -> None:
    """Put the imported values that the form doesn't show onto the posting (not saved).

    keep_html: False when you changed the description text in the form; then your text
    wins and the imported HTML is dropped (as when editing, see PostingForm.save()).
    """
    if keep_html:
        posting.description_html = extras.get("description_html", "")
    for name in ("date_posted", "valid_through"):
        if value := extras.get(name):
            setattr(posting, name, date.fromisoformat(value))
    for name in ("postal_code", "location_text", "country", "posting_language"):
        if value := extras.get(name):
            setattr(posting, name, value)
    posting.raw_data = extras.get("raw_data", {})


def _already_saved(canonical_url: str, external_id: str) -> JobPosting | None:
    """A saved posting with the same job id (any source) or the same clean link."""
    matches = Q()
    if external_id:
        matches |= Q(external_id=external_id)
    if canonical_url:
        matches |= Q(canonical_url=canonical_url)
    if not matches:
        return None
    return JobPosting.objects.filter(matches).first()


def _match_company(name: str) -> str:
    """The name of a company you already have that is the same company ("ACME AG" for
    "Acme GmbH": legal forms and spelling ignored, as in the fingerprint), else the name.
    The form then links that company instead of adding a second one."""
    key = normalize_company(name)
    if key:
        for existing in Company.objects.values_list("name", flat=True):
            if normalize_company(existing) == key:
                return existing
    return name


def _fill_in(result: ImportResult, extracted: ExtractedPosting, final_url: str) -> None:
    """Turn what was read into form values (`initial`) and the rest (`extras`)."""
    description_html = sanitize_html(extracted.description_html)
    values: dict[str, Any] = {
        "title": extracted.title,
        "company_name": _match_company(extracted.company_name),
        "city": extracted.city,
        "remote_type": extracted.remote_type,
        "employment_type": extracted.employment_type,
        "contract_type": extracted.contract_type,
        "salary_min": extracted.salary_min,
        "salary_max": extracted.salary_max,
        "salary_currency": extracted.salary_currency,
        "salary_period": extracted.salary_period,
        "description_text": (
            html_to_text(description_html) if description_html else extracted.description_text
        ),
    }
    filled = {name: value for name, value in values.items() if value not in ("", None)}
    result.initial.update(filled)
    result.filled = len(filled)
    result.outcome = "ready"
    result.extras = {
        "description_html": description_html,
        "date_posted": extracted.date_posted.isoformat() if extracted.date_posted else "",
        "valid_through": extracted.valid_through.isoformat() if extracted.valid_through else "",
        "postal_code": extracted.postal_code,
        "location_text": extracted.location_text,
        "country": extracted.country,
        "posting_language": extracted.posting_language,
        # Everything that was read, unchanged, so the posting can be read again later.
        "raw_data": {
            "imported_from": result.url,
            "final_url": final_url,
            "imported_at": timezone.now().isoformat(),
            "found_via": extracted.found_via,
            **extracted.raw,
        },
    }

"""Reading a job posting out of a web page's HTML.

Job sites put the posting into the page twice: once for people (the visible text) and once
for machines, mainly for Google Jobs. The machine version is JSON-LD:

    <script type="application/ld+json">
      {"@context": "https://schema.org", "@type": "JobPosting",
       "title": "Python Developer (m/w/d)",
       "hiringOrganization": {"@type": "Organization", "name": "Acme GmbH"},
       "jobLocation": {"@type": "Place", "address": {"addressLocality": "Hamburg"}},
       ...}
    </script>

The field names come from the schema.org standard, so ONE reader works for every site
that follows it, and it keeps working when the site changes its design. Pages without
JSON-LD still have Open Graph / meta tags (og:title, og:description), used as a fallback.

Everything here is plain Python on a string: no internet, no database.
"""

import html
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any

from ..models import ContractType, EmploymentType, PostingLanguage, RemoteType, SalaryPeriod

# Longest texts the posting model accepts (CharField max_length).
MAX_TITLE = MAX_COMPANY = MAX_LOCATION = 200
MAX_CITY = 100
MAX_POSTAL_CODE = 10

# schema.org employmentType -> our choices. TEMPORARY says "fixed-term", which is the
# contract type here, not the employment type.
EMPLOYMENT_TYPES = {
    "FULL_TIME": EmploymentType.FULL_TIME,
    "PART_TIME": EmploymentType.PART_TIME,
    "INTERN": EmploymentType.INTERNSHIP,
    "INTERNSHIP": EmploymentType.INTERNSHIP,
    "CONTRACTOR": EmploymentType.FREELANCE,
}
SALARY_PERIODS = {
    "YEAR": SalaryPeriod.YEAR,
    "MONTH": SalaryPeriod.MONTH,
    "HOUR": SalaryPeriod.HOUR,
}
CURRENCIES = frozenset({"EUR", "CHF", "GBP", "USD"})  # organizer.core.models.Currency
# addressCountry is supposed to be a two-letter code, but some sites write the name.
COUNTRY_NAMES = {
    "germany": "DE",
    "deutschland": "DE",
    "austria": "AT",
    "österreich": "AT",
    "switzerland": "CH",
    "schweiz": "CH",
}


@dataclass
class ExtractedPosting:
    """What could be read from a page. Empty values ("" / None) mean "not found"."""

    title: str = ""
    company_name: str = ""
    location_text: str = ""
    city: str = ""
    postal_code: str = ""
    country: str = ""  # two-letter code, e.g. "DE"
    remote_type: str = ""
    employment_type: str = ""
    contract_type: str = ""
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str = ""
    salary_period: str = ""
    date_posted: date | None = None
    valid_through: date | None = None
    posting_language: str = ""
    description_html: str = ""  # NOT safe to show yet: see sanitize.py
    description_text: str = ""  # plain text (from meta tags, when there is no HTML)
    found_via: str = ""  # "json-ld", "meta", "page" (bookmarklet) or "" (nothing)
    # What was read, unchanged: the JSON-LD object and the meta tags (for raw_data).
    raw: dict[str, Any] = field(default_factory=dict)


def extract_posting(page_html: str) -> ExtractedPosting:
    """Read a job posting from a page: JSON-LD first, else the meta tags."""
    parser = _PageParser()
    parser.feed(page_html)
    parser.close()

    posting = extract_from_parts(parser.json_ld, parser.meta, parser.title)
    posting.posting_language = _language(parser.lang)
    return posting


def extract_from_parts(json_ld: list[str], meta: dict[str, str], title: str) -> ExtractedPosting:
    """The same, from the parts of a page: JSON-LD texts, meta tags and <title>.

    The bookmarklet sends exactly these parts (capture.py), not the whole page.
    """
    job = _find_job_posting(json_ld)
    if job is not None:
        posting = _from_json_ld(job)
        posting.raw = {"json_ld": job, "meta": meta}
    else:
        posting = _from_meta(meta, title)
        posting.raw = {"meta": meta} if posting.found_via else {}
    return posting


# --- Reading the HTML ----------------------------------------------------------------------


class _PageParser(HTMLParser):
    """Collects the JSON-LD blocks, the meta tags, <title> and <html lang="...">.

    HTMLParser (Python's built-in) calls handle_starttag / handle_data / handle_endtag
    while it reads the page from top to bottom; we only remember what we need.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.json_ld: list[str] = []
        self.meta: dict[str, str] = {}
        self.title = ""
        self.lang = ""
        self._in: str | None = None  # "json-ld" or "title" while inside one of those
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "html":
            self.lang = values.get("lang", "")
        elif tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._start("json-ld")
        elif tag == "title" and not self.title:
            self._start("title")
        elif tag == "meta":
            # <meta property="og:title" content="..."> or <meta name="description" ...>
            key = (values.get("property") or values.get("name") or "").lower()
            if key and "content" in values and key not in self.meta:
                self.meta[key] = values["content"].strip()

    def handle_data(self, data: str) -> None:
        if self._in:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._in == "json-ld" and tag == "script":
            self.json_ld.append("".join(self._buffer))
            self._in = None
        elif self._in == "title" and tag == "title":
            self.title = " ".join("".join(self._buffer).split())
            self._in = None

    def _start(self, what: str) -> None:
        self._in = what
        self._buffer = []


def _language(lang: str) -> str:
    """<html lang="de-DE"> -> "de"; anything else that is set -> "other"."""
    code = lang.strip().lower()[:2]
    if not code:
        return ""
    return code if code in (PostingLanguage.GERMAN, PostingLanguage.ENGLISH) else "other"


# --- JSON-LD -------------------------------------------------------------------------------


def _find_job_posting(blocks: list[str]) -> dict[str, Any] | None:
    """The first JobPosting object in the page's JSON-LD blocks, wherever it is nested."""
    for block in blocks:
        # Some sites wrap the JSON in an HTML comment or CDATA marker.
        text = re.sub(r"^\s*(<!--|<!\[CDATA\[)|(-->|\]\]>)\s*$", "", block.strip())
        try:
            # strict=False: allow raw line breaks inside strings (common in descriptions).
            data = json.loads(text, strict=False)
        except ValueError:  # broken JSON: try the next block
            continue
        if (job := _search(data, depth=0)) is not None:
            return job
    return None


def _search(data: Any, depth: int) -> dict[str, Any] | None:
    """Look for {"@type": "JobPosting"} in lists, "@graph" and nested objects."""
    if depth > 5:  # a sane limit: real pages nest 1-3 levels
        return None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        types = data.get("@type")
        types = types if isinstance(types, list) else [types]
        if "JobPosting" in types:
            return data
        items = list(data.values())  # includes "@graph"
    else:
        return None
    for item in items:
        if (found := _search(item, depth + 1)) is not None:
            return found
    return None


def _from_json_ld(job: dict[str, Any]) -> ExtractedPosting:
    posting = ExtractedPosting(found_via="json-ld")
    posting.title = _clip(_text(job.get("title") or job.get("name")), MAX_TITLE)
    posting.company_name = _clip(_name(job.get("hiringOrganization")), MAX_COMPANY)

    address = _address(job.get("jobLocation"))
    posting.city = _clip(_text(address.get("addressLocality")), MAX_CITY)
    posting.postal_code = _clip(_text(address.get("postalCode")), MAX_POSTAL_CODE)
    posting.country = _country(address.get("addressCountry"))
    parts = (posting.postal_code, posting.city, _text(address.get("addressRegion")))
    posting.location_text = _clip(" ".join(part for part in parts if part), MAX_LOCATION)

    location_types = {_text(value).upper() for value in _as_list(job.get("jobLocationType"))}
    if "TELECOMMUTE" in location_types:
        posting.remote_type = RemoteType.REMOTE

    for value in _as_list(job.get("employmentType")):
        code = _text(value).upper().replace("-", "_").replace(" ", "_")
        if code == "TEMPORARY":
            posting.contract_type = ContractType.FIXED_TERM
        elif code in EMPLOYMENT_TYPES and not posting.employment_type:
            posting.employment_type = EMPLOYMENT_TYPES[code]

    _read_salary(posting, job.get("baseSalary"))
    posting.date_posted = _date(job.get("datePosted"))
    posting.valid_through = _date(job.get("validThrough"))
    if (
        posting.date_posted
        and posting.valid_through
        and posting.valid_through < posting.date_posted
    ):
        posting.valid_through = None  # the model refuses that; better empty than wrong

    description = job.get("description")
    description = description.strip() if isinstance(description, str) else ""
    # The description is HTML already ("<p>Tom &amp; Jerry</p>"), so it is NOT decoded like
    # the other texts. Some sites escape it once more ("&lt;p&gt;..."): then decode once.
    if "<" not in description and "&lt;" in description:
        description = html.unescape(description)
    posting.description_html = description
    return posting


def _read_salary(posting: ExtractedPosting, salary: Any) -> None:
    """baseSalary: {"currency": "EUR", "value": {"minValue": 55000, "maxValue": 70000,
    "unitText": "YEAR"}}, or "value" as a plain number."""
    if not isinstance(salary, dict):
        return
    value = salary.get("value")
    if isinstance(value, dict):
        low = _amount(value.get("minValue")) or _amount(value.get("value"))
        high = _amount(value.get("maxValue")) or _amount(value.get("value"))
        unit = _text(value.get("unitText") or salary.get("unitText")).upper()
    else:
        low = high = _amount(value)
        unit = _text(salary.get("unitText")).upper()
    if unit not in SALARY_PERIODS or not (low or high):
        return  # per week/day, or no amount: can't be stored correctly, so leave it out
    if low and high and low > high:
        low, high = high, low
    posting.salary_min, posting.salary_max = low, high
    posting.salary_period = SALARY_PERIODS[unit]
    currency = _text(salary.get("currency")).upper()
    posting.salary_currency = currency if currency in CURRENCIES else ""


# --- Meta tags (fallback) -----------------------------------------------------------------


def _from_meta(meta: dict[str, str], title_tag: str) -> ExtractedPosting:
    title = meta.get("og:title") or meta.get("twitter:title") or title_tag
    description = (
        meta.get("og:description") or meta.get("twitter:description") or meta.get("description")
    )
    if not (title or description):
        return ExtractedPosting()
    return ExtractedPosting(
        found_via="meta",
        title=_clip(html.unescape(title or ""), MAX_TITLE),
        description_text=html.unescape(description or ""),
    )


# --- Small helpers --------------------------------------------------------------------------


def _text(value: Any) -> str:
    """A JSON value as clean text: "" for missing values, entities decoded, spaces trimmed."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    return " ".join(html.unescape(str(value)).split())


def _clip(text: str, length: int) -> str:
    return text[:length].strip()


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _name(value: Any) -> str:
    """hiringOrganization is an object with "name", or sometimes just the name."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        return _text(value.get("name"))
    return _text(value)


def _address(location: Any) -> dict[str, Any]:
    """The first jobLocation's address as a dict ({} when there is none)."""
    if isinstance(location, list):
        location = location[0] if location else None
    if not isinstance(location, dict):
        return {}
    address = location.get("address", location)
    if isinstance(address, list):
        address = address[0] if address else {}
    if isinstance(address, str):  # "Hamburg" or "Hamburg, Germany"
        return {"addressLocality": address.split(",")[0]}
    return address if isinstance(address, dict) else {}


def _country(value: Any) -> str:
    """Two-letter code from "DE", {"name": "DE"} or "Deutschland"; unknown -> ""."""
    name = _name(value)
    if len(name) == 2 and name.isalpha():
        return name.upper()
    return COUNTRY_NAMES.get(name.lower(), "")


def _amount(value: Any) -> int | None:
    """55000, "55000", "55000.00" -> 55000. Whole units, like the posting model stores."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return int(amount.to_integral_value())


def _date(value: Any) -> date | None:
    """A date from "2026-11-30" or "2026-11-30T08:00:00+01:00"; None when unreadable."""
    text = _text(value)
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None

"""Reading what the bookmarklet sends: parts of the job page you have open.

The data comes from another website, so nothing about it is trusted: every value is checked
and cut to a sensible length here, and the description is cleaned later (sanitize.py).
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from .extract import MAX_COMPANY, MAX_TITLE, ExtractedPosting, extract_from_parts

MAX_URL = 2000  # like JobPosting.url
MAX_SELECTION = 50_000  # characters; a long job ad has about 10,000

# Search pages that show one job beside the list (Indeed, LinkedIn) have its id in the link.
SIDE_PANEL_PARAMS = ("vjk", "currentJobId")


class CaptureError(Exception):
    """The data can't be used; the message is shown to the user."""


@dataclass
class CapturedPage:
    url: str
    title: str = ""  # the text on the browser tab
    meta: dict[str, str] = field(default_factory=dict)
    json_ld: list[str] = field(default_factory=list)
    selection: str = ""  # the text you selected before clicking the bookmarklet
    # LinkedIn and Indeed only: the texts of the page's links to the job and the company.
    job_title: str = ""
    company: str = ""


def parse_capture(text: str) -> CapturedPage:
    """The JSON text from the bookmarklet -> CapturedPage. Wrong types become empty values."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):  # RecursionError: thousands of nested brackets
        data = None
    if not isinstance(data, dict):
        raise CaptureError("The data from the bookmarklet couldn't be read.")

    url = _string(data.get("url"))
    try:
        URLValidator(schemes=["http", "https"])(url)
    except ValidationError:
        url = ""
    if not url or len(url) > MAX_URL:
        raise CaptureError("The bookmarklet only works on web pages with a normal link.")

    meta = data.get("meta")
    json_ld = data.get("json_ld")
    return CapturedPage(
        url=url,
        title=" ".join(_string(data.get("title")).split()),
        meta={k: _string(v) for k, v in meta.items()} if isinstance(meta, dict) else {},
        json_ld=[_string(block) for block in json_ld] if isinstance(json_ld, list) else [],
        selection=_string(data.get("selection")).strip()[:MAX_SELECTION],
        job_title=" ".join(_string(data.get("job_title")).split())[:MAX_TITLE],
        company=" ".join(_string(data.get("company")).split())[:MAX_COMPANY],
    )


def extract_capture(page: CapturedPage) -> ExtractedPosting:
    """JSON-LD first, else the tab's title and the meta tags, plus the text you selected."""
    parts = urlsplit(page.url)
    if any(name in parse_qs(parts.query) for name in SIDE_PANEL_PARAMS):
        # The tab title and the hidden data describe the SEARCH, not the job. The links to
        # the job and the company are about the right job.
        posting = _from_links(page)
    else:
        posting = extract_from_parts(page.json_ld, page.meta, page.title)
        host = parts.hostname or ""
        if posting.found_via != "json-ld" and (
            host == "linkedin.com" or host.endswith(".linkedin.com")
        ):
            # LinkedIn's meta tags describe LinkedIn, not the job: only the tab title helps.
            title, company = _linkedin_title(page.title)
            posting = _from_links(page)
            if title:
                posting = ExtractedPosting(title=title, company_name=company, found_via="page")
    # The selected text beats the one-sentence summary in the meta tags, but not the full
    # description in the JSON-LD.
    if page.selection and not posting.description_html:
        posting.description_text = page.selection
        posting.found_via = posting.found_via or "page"
    return posting


def _from_links(page: CapturedPage) -> ExtractedPosting:
    return ExtractedPosting(
        title=page.job_title,
        company_name=page.company,
        found_via="page" if page.job_title or page.company else "",
    )


def _linkedin_title(tab_title: str) -> tuple[str, str]:
    """ "(3) Python Developer | Acme GmbH | LinkedIn" -> ("Python Developer", "Acme GmbH").

    "(3)" is the number of unread notifications. Any other pattern gives empty texts.
    """
    parts = re.sub(r"^\(\d+\+?\)\s*", "", tab_title).split(" | ")
    if len(parts) < 3 or parts[-1] != "LinkedIn":
        return "", ""
    # The job title may contain " | " itself, so count from the end.
    return " | ".join(parts[:-2])[:MAX_TITLE], parts[-2][:MAX_COMPANY]


def _string(value: Any) -> str:
    """Text that every database can store: no NUL characters, no broken emoji halves."""
    if not isinstance(value, str):
        return ""
    return value.replace("\x00", "").encode("utf-8", "ignore").decode()

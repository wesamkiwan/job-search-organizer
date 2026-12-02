"""Recognising the same job ad twice: canonical URL, the site's own job id, fingerprint.

Plain functions without the database, so they are easy to test and can be used by the
model, a data migration and a management command alike. See docs/adr/0008.

Three signals, from strongest to weakest:

1. external_id: the job's id at the site ("linkedin:4012345678"). Same id = same ad.
2. canonical_url: the link without tracking junk. Same link = almost surely the same ad.
3. fingerprint: a hash of company + title + city. Same fingerprint = probably the same
   job, maybe posted on two different sites (or re-posted, or two openings).
"""

import hashlib
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# --- Canonical URL -----------------------------------------------------------------------

# Query parameters that only say WHERE you clicked (newsletter, ad, search page), not
# WHICH page it is. Compared in lower case.
# ruff format would put one value per line; fmt: off/on keeps the grouped layout.
# fmt: off
TRACKING_PARAMS = frozenset(
    {
        "gclid", "gbraid", "wbraid", "dclid", "fbclid", "msclkid", "yclid", "igshid",
        "mc_cid", "mc_eid", "_hsenc", "_hsmi",
        "ref", "referrer", "refid", "trk", "trkinfo", "trackingid", "lipi", "lici", "ebp",
        "originalsubdomain",
    }
)
# fmt: on
TRACKING_PREFIXES = ("utm_",)  # utm_source, utm_medium, utm_campaign, ...


@dataclass(frozen=True)  # frozen: the values can't be changed after creation
class CanonicalUrl:
    url: str  # "" when there was no link
    external_id: str  # "" when the site isn't known or the link has no job id


def canonicalize_url(url: str) -> CanonicalUrl:
    """One spelling per page: "https://www.LinkedIn.com/jobs/view/123/?trk=x#top" and
    "http://linkedin.com/jobs/view/123" both become "https://linkedin.com/jobs/view/123".

    Known job sites get their own rule (and their job id is read); every other link gets
    the general clean-up. Not-a-web-link text is returned trimmed, without an id.
    """
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return CanonicalUrl(url, "")

    # .hostname is already lower case and without the port. "www." adds nothing.
    host = parts.hostname.removeprefix("www.")
    query = parse_qsl(parts.query, keep_blank_values=True)  # [("jk", "abc"), ...]

    for matches_host, rule in SITE_RULES:
        if matches_host(host) and (found := rule(host, parts.path, query)):
            return found

    kept = sorted(
        (key, value)
        for key, value in query
        if key.lower() not in TRACKING_PARAMS and not key.lower().startswith(TRACKING_PREFIXES)
    )
    path = parts.path.rstrip("/") or "/"  # "/jobs/" and "/jobs" are the same page
    # The #fragment is dropped: it only scrolls within the page.
    return CanonicalUrl(urlunsplit(("https", host, path, urlencode(kept), "")), "")


# --- Site rules --------------------------------------------------------------------------
# Each rule gets (host, path, query) and returns a CanonicalUrl, or None when the link
# isn't a job page of that site (then the general clean-up is used).


def _is_site(domain: str) -> Callable[[str], bool]:
    """matches "linkedin.com" itself and every subdomain such as "de.linkedin.com"."""
    return lambda host: host == domain or host.endswith("." + domain)


# /jobs/view/4012345678/ or /jobs/view/python-developer-at-acme-4012345678
# (?:...) groups without capturing; [\w%-]*- is the optional "title-at-company-" part.
_LINKEDIN_VIEW = re.compile(r"/jobs/view/(?:[\w%-]*-)?(\d{5,})/?$")


def _linkedin(host: str, path: str, query: list[tuple[str, str]]) -> CanonicalUrl | None:
    match = _LINKEDIN_VIEW.search(path)
    job_id = match.group(1) if match else dict(query).get("currentJobId", "")
    if not job_id.isdigit():  # search pages show a job in a side panel: ?currentJobId=
        return None
    return CanonicalUrl(f"https://linkedin.com/jobs/view/{job_id}", f"linkedin:{job_id}")


# /stellenangebote--Python-Developer-Hamburg-Acme-GmbH--12345678-inline.html
_STEPSTONE_JOB = re.compile(r"--(\d{5,})-inline\.html$")


def _stepstone(host: str, path: str, query: list[tuple[str, str]]) -> CanonicalUrl | None:
    match = _STEPSTONE_JOB.search(path)
    if not match:
        return None
    # The whole query is tracking (search terms, position in the result list).
    return CanonicalUrl(f"https://{host}{path}", f"stepstone:{match.group(1)}")


def _indeed(host: str, path: str, query: list[tuple[str, str]]) -> CanonicalUrl | None:
    # The job key is in ?jk= (job page, click links) or ?vjk= (search page side panel).
    params = dict(query)
    job_key = params.get("jk") or params.get("vjk") or ""
    if not re.fullmatch(r"[0-9a-f]{16}", job_key):
        return None
    return CanonicalUrl(f"https://{host}/viewjob?jk={job_key}", f"indeed:{job_key}")


SITE_RULES = (
    (_is_site("linkedin.com"), _linkedin),
    (_is_site("stepstone.de"), _stepstone),
    (_is_site("indeed.com"), _indeed),
)
# Ids read from a link start with one of these. Ids from other places (Phase 6 adapters)
# don't, so a changed link only ever replaces or clears an id that came from a link.
URL_ID_PREFIXES = ("linkedin:", "stepstone:", "indeed:")


def is_url_derived(external_id: str) -> bool:
    return external_id.startswith(URL_ID_PREFIXES)


# --- Fingerprint -------------------------------------------------------------------------

# German job ads must address all genders: "(m/w/d)", "(w/m/d)", "(m/f/x)", "(all genders)".
_GENDER_NOTE = re.compile(
    r"\(\s*(?:[mwfdx]\s*[/|,]\s*){1,3}[mwfdx]\s*\)"  # (m/w/d), (w|m|d), (m/f)
    r"|\b[mwfd]\s*/\s*[mwfd]\s*/\s*[mwfdx]\b"  # m/w/d without brackets
    r"|\(\s*(?:all genders|gn\*?|div(?:ers)?)\s*\)"
)
# Legal forms say nothing about which company it is: "Acme GmbH" = "ACME AG" here.
# Compared after normalising (lower case, umlauts written out, dots removed).
# fmt: off
_LEGAL_FORMS = frozenset(
    {
        "gmbh", "mbh", "ag", "se", "kg", "kgaa", "ohg", "gbr", "ug", "ev", "eg", "co",
        "haftungsbeschraenkt", "ltd", "limited", "inc", "llc", "plc", "corp", "bv", "nv",
        "sa", "sarl", "srl", "spa",
    }
)
# fmt: on
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})


def normalize_text(text: str) -> str:
    """Lower case, umlauts written out, accents and punctuation gone, single spaces.

    "Müller & Söhne" -> "mueller soehne", "Café-Bar" -> "cafe bar".
    """
    # casefold() is a stronger lower(): it also turns "ß" into "ss".
    text = text.casefold().translate(_UMLAUTS)
    # NFKD splits "é" into "e" + an accent mark; the marks (category "Mn") are dropped.
    text = "".join(
        char for char in unicodedata.normalize("NFKD", text) if unicodedata.category(char) != "Mn"
    )
    text = re.sub(r"[.']", "", text)  # "e.V." -> "ev", "node.js" -> "nodejs"
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def normalize_title(title: str) -> str:
    return normalize_text(_GENDER_NOTE.sub(" ", title.casefold()))


def normalize_company(name: str) -> str:
    return " ".join(word for word in normalize_text(name).split() if word not in _LEGAL_FORMS)


def fingerprint(company: str, title: str, city: str, *, remote: bool = False) -> str:
    """SHA-256 of "company|title|city", normalised; "" without company or title.

    A remote job without a city uses "remote" as its city, so remote jobs still match.
    """
    company, title = normalize_company(company), normalize_title(title)
    if not (company and title):
        return ""  # too little to compare: every untitled posting would "match"
    place = normalize_text(city) or ("remote" if remote else "")
    # A hash turns any text into a fixed 64-character code: short to store and index.
    return hashlib.sha256(f"{company}|{title}|{place}".encode()).hexdigest()


# --- Everything at once ------------------------------------------------------------------


@dataclass(frozen=True)
class PostingIdentity:
    canonical_url: str
    external_id: str
    fingerprint: str


def identify_posting(
    *, url: str, company: str, title: str, city: str, remote: bool
) -> PostingIdentity:
    """The three duplicate signals for one posting's values."""
    canonical = canonicalize_url(url)
    return PostingIdentity(
        canonical_url=canonical.url,
        external_id=canonical.external_id,
        fingerprint=fingerprint(company, title, city, remote=remote),
    )

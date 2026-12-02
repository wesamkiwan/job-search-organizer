"""Downloading ONE web page, safely.

The danger is called SSRF (server-side request forgery): the app downloads whatever link
it is given, FROM THE SERVER. A link can point to places that only the server can reach:

    http://127.0.0.1:8000/admin/        this app itself
    http://192.168.1.1/                 your router
    http://169.254.169.254/latest/...   on a cloud server: the secret access keys

Locally the risk is small, but this app will be hosted (Phase 8), so the rules are here
from the start:

1. Only http/https on the standard ports (80, 443), no "user:password@" in the link.
2. Look up the host's IP addresses FIRST and refuse anything that isn't a public internet
   address (private, loopback, link-local, multicast, reserved...).
3. Follow redirects ourselves (at most 5) and check every new address again: otherwise a
   harmless-looking link could simply redirect to http://127.0.0.1/.
4. Limits: 10 seconds, 2 MB, HTML only.

Known gap (see docs/adr/0009): between our DNS look-up and httpx's own one, a hostile DNS
server could change its answer ("DNS rebinding"). Closing that means connecting to the
checked IP ourselves; it is noted as hardening for the hosting phase.
"""

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass

import httpx

MAX_BYTES = 2_000_000  # a big job page is ~300 KB; anything far larger isn't a job ad
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(10.0, connect=5.0)  # seconds
HTML_TYPES = ("text/html", "application/xhtml+xml")
# An honest name instead of pretending to be Chrome: sites can see what we are.
HEADERS = {
    "User-Agent": "JobSearchOrganizer (personal job-search app; one page, on request)",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
}

# (host, port) -> its IP addresses as text. A parameter, so tests can fake the DNS.
Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """The page couldn't be downloaded; the message is shown to the user."""


@dataclass(frozen=True)
class FetchedPage:
    url: str  # where the page really was, after redirects
    html: str


def resolve_host(host: str, port: int) -> list[str]:
    """All IP addresses of a host name (IPv4 and IPv6), using the computer's DNS."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def check_url(url: str, resolve: Resolver = resolve_host) -> httpx.URL:
    """The URL, if it is safe to download from; else FetchError (rules 1 and 2)."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as error:
        raise FetchError("This isn't a valid web address.") from error
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise FetchError("Only web addresses (https://...) can be imported.")
    if parsed.port not in (None, 80, 443):
        raise FetchError("Only the standard web ports can be imported.")
    if parsed.userinfo:
        raise FetchError("Links with a user name or password can't be imported.")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addresses = resolve(parsed.host, port)
    except OSError as error:  # socket.gaierror: the name doesn't exist
        raise FetchError("The site's address could not be found.") from error
    if not addresses:
        raise FetchError("The site's address could not be found.")
    for address in addresses:
        if not _is_public(address):
            raise FetchError(
                "This address points inside your own network or computer, so it isn't downloaded."
            )
    return parsed


def _is_public(address: str) -> bool:
    """True only for a normal internet address (not 10.x, 192.168.x, 127.x, ::1, ...)."""
    ip = ipaddress.ip_address(address.split("%")[0])  # "fe80::1%eth0": drop the zone
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped  # "::ffff:127.0.0.1" is 127.0.0.1 in disguise
    return ip.is_global and not ip.is_multicast


def fetch_page(
    url: str, *, client: httpx.Client | None = None, resolve: Resolver = resolve_host
) -> FetchedPage:
    """Download one HTML page, following at most MAX_REDIRECTS redirects (rule 3).

    client: tests pass an httpx.Client with a MockTransport (a fake internet).
    """
    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT)
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            target = check_url(current, resolve)
            # follow_redirects=False: we want to check each redirect target ourselves.
            # stream(): read the body in pieces, so we can stop after MAX_BYTES.
            with client.stream("GET", target, headers=HEADERS, follow_redirects=False) as response:
                # is_redirect only looks at the status (301/302/303/307/308), so check
                # that the site also said WHERE to (a redirect without it is an error).
                location = response.headers.get("location")
                if response.is_redirect and location:
                    # join(): a relative "/jobs/1" is resolved against the current page.
                    current = str(target.join(location))
                    continue
                return _read(response)
        raise FetchError("The site redirected too many times.")
    except httpx.TimeoutException as error:
        raise FetchError("The site took too long to answer.") from error
    except httpx.HTTPError as error:  # connection refused, TLS problem, broken answer...
        raise FetchError("Could not connect to the site.") from error
    finally:  # runs in every case: success, return, or error
        if own_client:
            client.close()


def _read(response: httpx.Response) -> FetchedPage:
    """The page's HTML, after checking the status, the type and the size (rule 4)."""
    status = response.status_code
    if status in (401, 403, 429):
        raise FetchError(
            f"The site refused the download (error {status}). Many job sites block apps: "
            "fill in the form yourself."
        )
    if status in (404, 410):
        raise FetchError(f"The page wasn't found (error {status}). The ad may be offline.")
    if status != 200:
        raise FetchError(f"The site answered with an unexpected status ({status}).")

    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in HTML_TYPES:
        raise FetchError(f"This link isn't a web page ({content_type or 'unknown type'}).")
    too_large = FetchError("The page is too large to import (over 2 MB).")
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise too_large  # the site says so up front: don't even start reading

    body = bytearray()
    for chunk in response.iter_bytes():
        body.extend(chunk)
        if len(body) > MAX_BYTES:
            raise too_large
    return FetchedPage(url=str(response.url), html=_decode(bytes(body), response))


def _decode(body: bytes, response: httpx.Response) -> str:
    """Bytes -> text, with the charset the site names (UTF-8 when it names none)."""
    encoding = response.charset_encoding or "utf-8"
    try:
        return body.decode(encoding, errors="replace")
    except LookupError:  # a charset name Python doesn't know
        return body.decode("utf-8", errors="replace")

"""Downloading one page safely (jobs/importing/fetch.py).

No test here touches the internet: httpx.MockTransport is a fake internet (a function
that answers every request), and fake_resolve is a fake DNS.
"""

from collections.abc import Callable

import httpx
import pytest

from organizer.jobs.importing.fetch import (
    MAX_BYTES,
    FetchError,
    check_url,
    fetch_page,
    resolve_host,
)

PUBLIC_IP = "93.184.215.14"  # a normal internet address
# Fake DNS: these names point somewhere special; every other name gets PUBLIC_IP.
DNS = {
    "router.example": ["192.168.1.1"],
    "metadata.example": ["169.254.169.254"],
    "mixed.example": [PUBLIC_IP, "10.0.0.7"],  # ONE bad address is enough to refuse
    "nowhere.example": [],
}

Handler = Callable[[httpx.Request], httpx.Response]


def fake_resolve(host: str, port: int) -> list[str]:
    if host == "broken.example":
        raise OSError("Name or service not known")
    if host in DNS:
        return DNS[host]
    if host[0].isdigit() or ":" in host:  # an IP address written in the link
        return [host]
    return [PUBLIC_IP]


def html_response(
    body: str = "<html></html>", headers: dict[str, str] | None = None
) -> httpx.Response:
    all_headers = {"content-type": "text/html; charset=utf-8", **(headers or {})}
    return httpx.Response(200, headers=all_headers, content=body.encode())


def fetch(url: str, handler: Handler) -> str:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return fetch_page(url, client=client, resolve=fake_resolve).html


# --- Success ------------------------------------------------------------------------------


def test_downloads_a_page_with_honest_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return html_response("<html><title>Job</title></html>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    page = fetch_page("https://jobs.example/1", client=client, resolve=fake_resolve)
    assert page.html == "<html><title>Job</title></html>"
    assert page.url == "https://jobs.example/1"
    assert seen[0].headers["user-agent"].startswith("JobSearchOrganizer")
    assert "de-DE" in seen[0].headers["accept-language"]


def test_uses_the_charset_the_site_names() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = "<p>Müller</p>".encode("latin-1")
        return httpx.Response(
            200, headers={"content-type": "text/html; charset=iso-8859-1"}, content=body
        )

    assert fetch("https://jobs.example/", handler) == "<p>Müller</p>"


def test_unknown_charset_falls_back_to_utf8() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "text/html; charset=no-such-charset"}
        return httpx.Response(200, headers=headers, content="Köln".encode())

    assert fetch("https://jobs.example/", handler) == "Köln"


def test_xhtml_is_accepted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/xhtml+xml"}, text="ok")

    assert fetch("https://jobs.example/", handler) == "ok"


# --- Redirects ---------------------------------------------------------------------------


def test_follows_redirects_and_reports_the_final_address() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/short":
            return httpx.Response(301, headers={"location": "/jobs/42"})  # relative
        return html_response("final")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    page = fetch_page("https://jobs.example/short", client=client, resolve=fake_resolve)
    assert (page.url, page.html) == ("https://jobs.example/jobs/42", "final")


def test_a_redirect_into_the_local_network_is_refused() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://router.example/admin"})

    with pytest.raises(FetchError, match="inside your own network"):
        fetch("https://jobs.example/", handler)
    assert requested == ["https://jobs.example/"]  # the router was never contacted


def test_too_many_redirects() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": f"{request.url}x"})

    with pytest.raises(FetchError, match="redirected too many times"):
        fetch("https://jobs.example/", handler)


# --- Refused addresses (nothing is downloaded) -------------------------------------------


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://jobs.example/file", "Only web addresses"),
        ("file:///etc/passwd", "Only web addresses"),
        ("https://", "Only web addresses"),
        ("jobs.example/no-scheme", "Only web addresses"),
        ("https://jobs.example:8080/", "standard web ports"),
        ("https://admin:secret@jobs.example/", "user name or password"),
        ("http://[not-an-ip]/", "valid web address"),
        ("http://127.0.0.1:80/admin/", "inside your own network"),
        ("http://localhost.example@127.0.0.1/", "user name or password"),
        ("http://169.254.169.254/latest/meta-data/", "inside your own network"),
        ("http://metadata.example/", "inside your own network"),
        ("http://router.example/", "inside your own network"),
        ("http://10.1.2.3/", "inside your own network"),
        ("http://0.0.0.0/", "inside your own network"),
        ("http://[::1]/", "inside your own network"),
        ("http://[::ffff:127.0.0.1]/", "inside your own network"),
        ("http://[fe80::1%25eth0]/", "inside your own network"),
        ("http://224.0.0.1/", "inside your own network"),
        ("https://mixed.example/", "inside your own network"),
        ("https://broken.example/", "could not be found"),
        ("https://nowhere.example/", "could not be found"),
    ],
)
def test_refused_addresses(url: str, message: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("must not be called")

    with pytest.raises(FetchError, match=message):
        fetch(url, handler)


def test_check_url_accepts_a_public_address() -> None:
    assert (
        str(check_url("https://jobs.example/1?x=2", fake_resolve)) == "https://jobs.example/1?x=2"
    )


def test_the_real_resolver_finds_localhost_and_it_is_refused() -> None:
    # Uses the computer's own name lookup (no internet needed for "localhost").
    assert any(address in ("127.0.0.1", "::1") for address in resolve_host("localhost", 80))
    with pytest.raises(FetchError, match="inside your own network"):
        fetch_page("http://localhost/")  # also the path that creates (and closes) its own client


# --- Bad answers ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (403, "refused the download \\(error 403\\)"),
        (429, "refused the download \\(error 429\\)"),
        (404, "wasn't found \\(error 404\\)"),
        (410, "wasn't found \\(error 410\\)"),
        (500, "unexpected status \\(500\\)"),
        (204, "unexpected status \\(204\\)"),
        (302, "unexpected status \\(302\\)"),  # a redirect without a Location header
    ],
)
def test_error_statuses(status: int, message: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"content-type": "text/html"})

    with pytest.raises(FetchError, match=message):
        fetch("https://jobs.example/", handler)


@pytest.mark.parametrize(
    ("content_type", "message"),
    [("application/pdf", "isn't a web page \\(application/pdf\\)"), ("", "unknown type")],
)
def test_only_html_is_read(content_type: str, message: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": content_type} if content_type else {}
        return httpx.Response(200, headers=headers, content=b"%PDF-1.7")

    with pytest.raises(FetchError, match=message):
        fetch("https://jobs.example/cv.pdf", handler)


def test_too_large_when_the_site_says_so() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return html_response("small", headers={"content-length": str(MAX_BYTES + 1)})

    with pytest.raises(FetchError, match="too large"):
        fetch("https://jobs.example/", handler)


def test_too_large_while_reading() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # A stream without Content-Length: the size is only known while reading.
        chunks = (b"x" * 500_000 for _ in range(5))
        return httpx.Response(200, headers={"content-type": "text/html"}, content=chunks)

    with pytest.raises(FetchError, match="too large"):
        fetch("https://jobs.example/", handler)


def test_broken_content_length_is_ignored() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/html", "content-length": "lots"}, content=b"ok"
        )

    assert fetch("https://jobs.example/", handler) == "ok"


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (httpx.ReadTimeout("slow"), "took too long"),
        (httpx.ConnectError("refused"), "Could not connect"),
    ],
)
def test_network_problems(error: Exception, message: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(FetchError, match=message):
        fetch("https://jobs.example/", handler)

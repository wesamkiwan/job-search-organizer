"""Safe connections (jobs/importing/network.py), tested with a real server on this computer."""

import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator

import httpcore
import httpx
import pytest

from organizer.jobs.importing import network
from organizer.jobs.importing.fetch import FetchError, fetch_page

PUBLIC_IP = "93.184.215.14"
Answer = Callable[[socket.socket], None]


def to_this_computer(host: str, port: int) -> list[str]:
    return ["127.0.0.1"]


@pytest.fixture
def serve() -> Iterator[Callable[[Answer], int]]:
    """serve(answer) starts a tiny server for one request and returns its port."""
    listeners: list[socket.socket] = []

    def start(answer: Answer) -> int:
        listener = socket.create_server(("127.0.0.1", 0))  # port 0: any free port
        listeners.append(listener)

        def run() -> None:
            connection, _ = listener.accept()
            with connection:
                answer(connection)

        threading.Thread(target=run, daemon=True).start()
        return int(listener.getsockname()[1])

    yield start
    for listener in listeners:
        listener.close()


@pytest.fixture
def allow_this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "is_public", lambda address: True)


@pytest.mark.usefixtures("allow_this_computer")
def test_connects_to_the_checked_address_with_the_sites_name(
    serve: Callable[[Answer], int],
) -> None:
    requests: list[bytes] = []

    def answer(connection: socket.socket) -> None:
        requests.append(connection.recv(65536))
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    port = serve(answer)
    # "jobs.example" doesn't exist: the connection only works through our own look-up.
    with network.safe_client(to_this_computer) as client:
        assert client.get(f"http://jobs.example:{port}/").text == "ok"
    assert f"Host: jobs.example:{port}".encode() in requests[0]


def test_dns_rebinding_is_refused() -> None:
    answers = [[PUBLIC_IP], ["127.0.0.1"]]  # harmless for the check, then this computer

    with pytest.raises(FetchError, match="inside your own network"):
        fetch_page("http://rebind.example/", resolve=lambda host, port: answers.pop(0))
    assert answers == []


@pytest.mark.usefixtures("allow_this_computer")
def test_a_site_that_sends_very_slowly_is_stopped(
    serve: Callable[[Answer], int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(network, "TOTAL_SECONDS", 0.5)

    def answer(connection: socket.socket) -> None:
        connection.recv(65536)
        try:
            connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
            for _ in range(200):  # 10 seconds, but never a long wait
                connection.sendall(b"x")
                time.sleep(0.05)
        except OSError:
            pass  # the app hung up: what we want

    port = serve(answer)
    started = time.monotonic()
    with network.safe_client(to_this_computer) as client, pytest.raises(httpx.ReadTimeout):
        client.get(f"http://slow.example:{port}/")
    assert time.monotonic() - started < 5


def test_the_next_address_is_tried(monkeypatch: pytest.MonkeyPatch) -> None:
    tried: list[str] = []

    def connect(self: object, host: str, *args: object) -> httpcore.NetworkStream:
        tried.append(host)
        if host != "2606:4700::1111":
            raise httpcore.ConnectError("refused")
        return httpcore.MockStream([b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n", b"ok"])

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", connect)
    addresses = ["2606:4700::1111", PUBLIC_IP]
    with network.safe_client(lambda host, port: addresses) as client:
        # https: the mock stream also plays the encrypted connection (start_tls).
        assert client.get("https://jobs.example/").text == "ok"
        assert tried == [PUBLIC_IP, "2606:4700::1111"]  # IPv4 first
        addresses.pop(0)
        with pytest.raises(httpx.ConnectError):
            client.get("http://other.example/")


def test_the_certificate_is_checked_for_the_sites_name() -> None:
    names: list[str | None] = []

    class Stream(httpcore.MockStream):
        def start_tls(
            self,
            ssl_context: ssl.SSLContext,
            server_hostname: str | None = None,
            timeout: float | None = None,
        ) -> httpcore.NetworkStream:
            assert ssl_context.check_hostname
            names.append(server_hostname)
            return self

    stream = network._SafeStream(Stream([]), time.monotonic() + 5)
    stream.start_tls(httpx.create_ssl_context(), "jobs.example")
    assert names == ["jobs.example"]

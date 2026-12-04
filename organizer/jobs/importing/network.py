"""Connections that can only go to public internet addresses, and not for too long.

httpx downloads pages with the help of httpcore, which lets us replace the part that opens
the connection (the "network backend"). Ours does two things the normal one doesn't:

1. It looks up the address, checks it, and connects to EXACTLY that address. With a check
   beforehand only, a hostile DNS server could answer "public" to our check and "192.168.1.1"
   to httpx a moment later ("DNS rebinding").
2. It stops everything after TOTAL_SECONDS. httpx's own timeout applies to each wait, so a
   site that sends one byte every few seconds could keep the app busy for hours.
"""

import ipaddress
import socket
import ssl
import time
from collections.abc import Callable, Iterable
from typing import Any

import httpcore
import httpx

TOTAL_SECONDS = 20.0  # for the whole download, redirects included
TIMEOUT = httpx.Timeout(10.0, connect=5.0)  # seconds, for each single wait

# (host, port) -> its IP addresses as text. A parameter, so tests can fake the DNS.
Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """The page couldn't be downloaded; the message is shown to the user."""


# --- Addresses -----------------------------------------------------------------------------


def resolve_host(host: str, port: int) -> list[str]:
    """All IP addresses of a host name (IPv4 and IPv6), using the computer's DNS."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def public_addresses(host: str, port: int, resolve: Resolver) -> list[str]:
    """The host's addresses, if ALL of them are public; else FetchError."""
    try:
        addresses = resolve(host, port)
    except OSError as error:  # socket.gaierror: the name doesn't exist
        raise FetchError("The site's address could not be found.") from error
    if not addresses:
        raise FetchError("The site's address could not be found.")
    for address in addresses:
        if not is_public(address):
            raise FetchError(
                "This address points inside your own network or computer, so it isn't downloaded."
            )
    return addresses


def is_public(address: str) -> bool:
    """True only for a normal internet address (not 10.x, 192.168.x, 127.x, ::1, ...)."""
    ip = ipaddress.ip_address(address.split("%")[0])  # "fe80::1%eth0": drop the zone
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped  # "::ffff:127.0.0.1" is 127.0.0.1 in disguise
    return ip.is_global and not ip.is_multicast


# --- Connections ---------------------------------------------------------------------------


def safe_client(resolve: Resolver) -> httpx.Client:
    """An httpx client with the rules above. Its time starts now: use it for one download."""
    # trust_env=False: ignore proxy settings of the computer. A proxy would open the
    # connection for us, without our checks.
    return httpx.Client(transport=_SafeTransport(resolve), timeout=TIMEOUT, trust_env=False)


class _SafeTransport(httpx.HTTPTransport):
    def __init__(self, resolve: Resolver) -> None:
        super().__init__()
        # httpx has no official option for the backend, so its connection pool is replaced.
        # If an update of httpx ever ignores this, the tests with a local server fail.
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            network_backend=_SafeBackend(resolve, time.monotonic() + TOTAL_SECONDS),
        )


def _time_left(deadline: float, timeout: float | None) -> float:
    """How long the next step may take: its own timeout or the rest of the total time."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise httpcore.ReadTimeout("The total time is up.")
    return left if timeout is None else min(timeout, left)


class _SafeBackend(httpcore.NetworkBackend):
    def __init__(self, resolve: Resolver, deadline: float) -> None:
        self.resolve = resolve
        self.deadline = deadline
        self.backend = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        addresses = public_addresses(host, port, self.resolve)
        # IPv4 first: IPv6 is often missing, e.g. inside Docker. Then try the next one.
        problem: Exception = httpcore.ConnectError("No address")
        for address in sorted(addresses, key=lambda address: ":" in address):
            try:
                stream = self.backend.connect_tcp(
                    address, port, _time_left(self.deadline, timeout), local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                problem = error
            else:
                return _SafeStream(stream, self.deadline)
        raise problem


class _SafeStream(httpcore.NetworkStream):
    """An open connection that stops at the deadline."""

    def __init__(self, stream: httpcore.NetworkStream, deadline: float) -> None:
        self.stream = stream
        self.deadline = deadline

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self.stream.read(max_bytes, _time_left(self.deadline, timeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.stream.write(buffer, _time_left(self.deadline, timeout))

    def close(self) -> None:
        self.stream.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        # server_hostname is still the site's NAME, so its certificate is checked as usual.
        timeout = _time_left(self.deadline, timeout)
        return _SafeStream(
            self.stream.start_tls(ssl_context, server_hostname, timeout), self.deadline
        )

    def get_extra_info(self, info: str) -> Any:
        return self.stream.get_extra_info(info)

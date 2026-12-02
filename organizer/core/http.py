"""Small helpers for requests and responses, shared by all apps."""

from django.http import HttpRequest


def is_htmx(request: HttpRequest) -> bool:
    """True when HTMX sent the request (it adds the header HX-Request: true)."""
    return request.headers.get("HX-Request") == "true"

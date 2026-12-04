"""Turns bookmarklet.js into the link you drag to your favourites bar."""

from pathlib import Path
from urllib.parse import quote

SCRIPT = Path(__file__).with_name("bookmarklet.js")


def bookmarklet_link(capture_url: str) -> str:
    """ "javascript:..." with the code in it; capture_url is where it sends the job.

    quote() writes spaces, quotes and line breaks as %20, %22, %0A, as links need it.
    """
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    code = "\n".join(line.strip() for line in lines if not line.strip().startswith("//"))
    return "javascript:" + quote(code.replace("__CAPTURE_URL__", capture_url))

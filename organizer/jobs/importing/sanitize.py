"""Making HTML from another site safe to show, and turning it into plain text.

Why: a job description arrives as HTML written by someone else. Shown as it is, a
<script> in it (or an onclick="..." attribute, or a javascript: link) would run inside
this app, with your login: that attack is called XSS (cross-site scripting).

The fix is an ALLOW-list: keep a few harmless formatting tags and attributes, drop
everything else. A block-list ("remove <script>") always misses some trick; an allow-list
can't. nh3 does the work: Python bindings for ammonia, a well-tested Rust library.
"""

import re
from html.parser import HTMLParser

import nh3

# Formatting that job descriptions actually use. No <img> (tracking pixels, big layout),
# no <table> (rarely useful, often layout junk), no <style>, <iframe>, <form>, ...
ALLOWED_TAGS = frozenset(
    {
        "p", "br", "hr", "div", "span",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "strong", "b", "em", "i", "u", "small", "sub", "sup",
        "ul", "ol", "li", "dl", "dt", "dd",
        "blockquote", "pre", "code", "a",
    }
)  # fmt: skip
# Only links keep an attribute. No "style", no "class", no "on..." event handlers.
ALLOWED_ATTRIBUTES = {"a": {"href", "title"}}
ALLOWED_URL_SCHEMES = frozenset({"http", "https", "mailto"})  # no javascript:, no data:


def sanitize_html(html: str) -> str:
    """The HTML with only safe tags and attributes left; their text content is kept.

    <script> and <style> are removed WITH their content (nh3's default). Links get
    rel="noopener noreferrer nofollow": the linked site can't control this tab, doesn't
    learn where you came from, and search engines would ignore the link.
    """
    if not html.strip():
        return ""
    cleaned = nh3.clean(
        html,
        tags=set(ALLOWED_TAGS),
        attributes={tag: set(names) for tag, names in ALLOWED_ATTRIBUTES.items()},
        url_schemes=set(ALLOWED_URL_SCHEMES),
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
    )
    return _remove_gaps(cleaned).strip()


# Only used on nh3's output, where these tags never have attributes: simple patterns are
# enough. (Reading unknown HTML with regular expressions would be a bad idea.)
_BLANK = r"(?:\s|&nbsp;|<br>)*"
_BLOCK = r"(?:p|div|h[1-6]|ul|ol|li|dl|dt|dd|blockquote|hr)"
_EMPTY_INLINE = re.compile(rf"<(strong|b|em|i|u|small|sub|sup|span)>({_BLANK})</\1>")
_EMPTY_BLOCK = re.compile(rf"<({_BLOCK})>{_BLANK}</\1>")
_MANY_BREAKS = re.compile(r"<br>(?:(?:\s|&nbsp;)*<br>)+")
_BREAKS_AFTER_BLOCK = re.compile(rf"(</{_BLOCK}>|<hr>)\s*(?:<br>\s*)+")
_BREAKS_BEFORE_BLOCK = re.compile(rf"(?:<br>\s*)+(?=</?{_BLOCK}>)")


def _remove_gaps(html: str) -> str:
    """Drop the empty paragraphs and extra <br> that many sites use as spacing.

    Our own CSS already puts space between paragraphs, so they would show as big gaps.
    """
    for _ in range(5):  # removing <b></b> can leave its <p></p> empty: look again
        before = html
        html = _EMPTY_INLINE.sub(r"\2", html)  # keep its space: "a<b> </b>b" is "a b"
        html = _EMPTY_BLOCK.sub("", html)
        if html == before:
            break
    html = _MANY_BREAKS.sub("<br><br>", html)
    html = _BREAKS_AFTER_BLOCK.sub(r"\1", html)
    return _BREAKS_BEFORE_BLOCK.sub("", html)


# Tags that start a new line in the plain text.
_BLOCK_TAGS = frozenset(
    {"p", "div", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl",
     "dt", "dd", "blockquote", "pre", "tr", "table", "section", "article"}
)  # fmt: skip


def html_to_text(html: str) -> str:
    """Plain text from HTML: one line per paragraph, "• " in front of list items.

    Kept in description_text, so the search and (later) the AI module can read the
    description without any HTML.
    """
    parser = _TextParser()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    text = "\n".join(lines)
    while "\n\n\n" in text:  # at most one empty line between paragraphs
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)  # "&amp;" -> "&"
        self.parts: list[str] = []
        self._skip = 0  # > 0 while inside <script> or <style>

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n• ")
        elif tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n\n")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS and tag != "li":  # the next <li> starts its own line
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)

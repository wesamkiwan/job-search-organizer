"""Template filters for job postings. Load with {% load postings %}."""

from django import template
from django.utils.safestring import SafeString, mark_safe

from organizer.jobs.importing.sanitize import sanitize_html

register = template.Library()


@register.filter
def clean_html(value: str) -> SafeString:
    """{{ posting.description_html|clean_html }}: the HTML, cleaned, ready to show.

    Templates escape every value ("<" becomes "&lt;"), so HTML would show as code.
    mark_safe() turns that off for this one value, which is only OK because
    sanitize_html() has removed everything dangerous right before. The import already
    stores cleaned HTML; cleaning again here costs little and protects against HTML that
    reached the database some other way ("defence in depth").
    """
    return mark_safe(sanitize_html(value or ""))  # noqa: S308 (cleaned right here)

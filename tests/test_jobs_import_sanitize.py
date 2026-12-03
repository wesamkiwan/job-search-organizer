"""Cleaning imported HTML, turning it into text, and showing it on the posting pages."""

import pytest
from django.template import Context, Template
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from organizer.customfields.models import BuiltinFieldSetting
from organizer.jobs.importing.sanitize import html_to_text, sanitize_html
from tests.factories import JobPostingFactory

# --- sanitize_html ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dirty", "clean"),
    [
        # Scripts and styles disappear together with their content.
        ("<p>Hi</p><script>alert(1)</script>", "<p>Hi</p>"),
        ("<style>body{display:none}</style><p>Hi</p>", "<p>Hi</p>"),
        # Event handlers, style and class attributes are dropped; the tag stays.
        ('<p onclick="evil()" style="color:red" class="x">Hi</p>', "<p>Hi</p>"),
        # javascript: and data: links lose their href.
        ('<a href="javascript:alert(1)">x</a>', '<a rel="noopener noreferrer nofollow">x</a>'),
        ('<a href="data:text/html,hi">x</a>', '<a rel="noopener noreferrer nofollow">x</a>'),
        # Unknown tags are removed, their text is kept.
        ("<section><img src=x onerror=evil()><b>Bold</b></section>", "<b>Bold</b>"),
        ("<iframe src='https://evil.example'></iframe><p>ok</p>", "<p>ok</p>"),
        # Comments go too.
        ("<p>a<!-- hidden --></p>", "<p>a</p>"),
        ("   ", ""),
    ],
)
def test_sanitize_html(dirty: str, clean: str) -> None:
    assert sanitize_html(dirty) == clean


def test_safe_links_keep_their_target_and_get_rel() -> None:
    html = sanitize_html('<a href="https://acme.example/apply" title="Apply" target="_top">Go</a>')
    assert html == (
        '<a href="https://acme.example/apply" title="Apply" '
        'rel="noopener noreferrer nofollow">Go</a>'
    )


def test_formatting_is_kept() -> None:
    html = "<h2>Tasks</h2><ul><li><strong>APIs</strong> &amp; tests</li></ul>"
    assert sanitize_html(html) == html


# --- html_to_text ------------------------------------------------------------------------------


def test_html_to_text_keeps_paragraphs_and_bullets() -> None:
    html = (
        "<p>Wir   suchen dich!</p><h2>Aufgaben</h2>"
        "<ul><li>APIs &amp; Tests</li><li>Reviews</li></ul>"
        "<script>ignored()</script><style>p{}</style><div>Ende<br>neu</div>"
    )
    assert html_to_text(html) == (
        "Wir suchen dich!\n\nAufgaben\n\n• APIs & Tests\n• Reviews\n\nEnde\nneu"
    )


def test_html_to_text_of_plain_text() -> None:
    assert html_to_text("  just text  ") == "just text"


def test_inline_tags_do_not_break_the_line() -> None:
    assert html_to_text("<p>Use <b>Django</b> and <em>HTMX</em>.</p>") == "Use Django and HTMX."


def test_stray_closing_script_tag_does_not_break_the_text() -> None:
    assert html_to_text("</script><p>Text</p>") == "Text"


# --- clean_html filter -----------------------------------------------------------------------


def test_clean_html_filter_cleans_and_marks_safe() -> None:
    template = Template("{% load postings %}{{ html|clean_html }}")
    html = '<p>Hi <b>there</b></p><script>alert(1)</script><img src="x" onerror="evil()">'
    assert template.render(Context({"html": html})) == "<p>Hi <b>there</b></p>"


def test_clean_html_filter_with_nothing() -> None:
    template = Template("{% load postings %}[{{ html|clean_html }}]")
    assert template.render(Context({"html": None})) == "[]"


# --- On the pages ------------------------------------------------------------------------------


@pytest.mark.django_db
def test_detail_and_preview_show_the_cleaned_html(admin_client: Client) -> None:
    posting = JobPostingFactory.create(
        description_text="Plain version",
        description_html="<h2>Tasks</h2><script>alert('x')</script><ul><li>APIs</li></ul>",
    )
    for url in (posting.get_absolute_url(), reverse("jobs:preview", args=[posting.pk])):
        response = admin_client.get(url)
        assertContains(response, '<div class="job-description"><h2>Tasks</h2><ul><li>APIs</li>')
        assertNotContains(response, "alert(")
        assertNotContains(response, "Plain version")


@pytest.mark.django_db
def test_detail_shows_the_text_when_there_is_no_html(admin_client: Client) -> None:
    posting = JobPostingFactory.create(description_text="<b>typed by you</b>")
    response = admin_client.get(posting.get_absolute_url())
    assertContains(response, "&lt;b&gt;typed by you&lt;/b&gt;")  # text is escaped, not HTML
    assertNotContains(response, "job-description")


@pytest.mark.django_db
def test_hidden_description_field_hides_the_html_too(admin_client: Client) -> None:
    BuiltinFieldSetting.objects.create(
        entity="posting", field_name="description_text", is_hidden=True
    )
    posting = JobPostingFactory.create(description_html="<p>Secret</p>")
    response = admin_client.get(posting.get_absolute_url())
    assertContains(response, "No description saved.")
    assertNotContains(response, "Secret")


@pytest.mark.django_db
def test_editing_the_text_drops_the_imported_html(admin_client: Client) -> None:
    posting = JobPostingFactory.create(description_text="Old", description_html="<p>Old</p>")
    data = {
        "title": posting.title,
        "source": posting.source.pk,
        "salary_currency": "EUR",
        "salary_period": "year",
        "description_text": "My own summary",
    }
    admin_client.post(reverse("jobs:edit", args=[posting.pk]), data)
    posting.refresh_from_db()
    assert posting.description_text == "My own summary"
    assert posting.description_html == ""


@pytest.mark.django_db
def test_browser_line_breaks_do_not_count_as_an_edit(admin_client: Client) -> None:
    # Browsers send a textarea's line breaks as \r\n; the stored text has \n.
    posting = JobPostingFactory.create(
        description_text="Line one\nLine two", description_html="<p>Line one</p><p>Line two</p>"
    )
    data = {
        "title": posting.title,
        "source": posting.source.pk,
        "salary_currency": "EUR",
        "salary_period": "year",
        "description_text": "Line one\r\nLine two",
    }
    admin_client.post(reverse("jobs:edit", args=[posting.pk]), data)
    posting.refresh_from_db()
    assert posting.description_html == "<p>Line one</p><p>Line two</p>"


@pytest.mark.django_db
def test_hidden_description_field_keeps_the_html_when_editing(admin_client: Client) -> None:
    BuiltinFieldSetting.objects.create(
        entity="posting", field_name="description_text", is_hidden=True
    )
    posting = JobPostingFactory.create(description_html="<p>Kept</p>")
    data = {
        "title": "Renamed",
        "source": posting.source.pk,
        "salary_currency": "EUR",
        "salary_period": "year",
    }
    admin_client.post(reverse("jobs:edit", args=[posting.pk]), data)
    posting.refresh_from_db()
    assert posting.title == "Renamed"
    assert posting.description_html == "<p>Kept</p>"


@pytest.mark.django_db
def test_editing_other_fields_keeps_the_imported_html(admin_client: Client) -> None:
    posting = JobPostingFactory.create(description_text="Old", description_html="<p>Old</p>")
    data = {
        "title": "New title",
        "source": posting.source.pk,
        "salary_currency": "EUR",
        "salary_period": "year",
        "description_text": "Old",
    }
    admin_client.post(reverse("jobs:edit", args=[posting.pk]), data)
    posting.refresh_from_db()
    assert posting.title == "New title"
    assert posting.description_html == "<p>Old</p>"


# --- Empty gaps (found with a real careers page) -------------------------------------------


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        # the real page: an "empty" bold paragraph, an empty div and two line breaks
        (
            "<p>Intro</p><p><strong><br></strong></p><div></div><br><br><h3>Tasks</h3>",
            "<p>Intro</p><h3>Tasks</h3>",
        ),
        ("<p>One</p><p>&nbsp;</p><p>Two</p>", "<p>One</p><p>Two</p>"),
        ("<p>Text<br></p>", "<p>Text</p>"),
        ("One<br><br><br><br>Two", "One<br><br>Two"),  # one empty line stays
        ("One<br>Two", "One<br>Two"),
        ("<p>a<b> </b>b</p>", "<p>a b</p>"),  # the words don't grow together
    ],
)
def test_empty_gaps_are_removed(html: str, expected: str) -> None:
    assert sanitize_html(html) == expected
    assert sanitize_html(expected) == expected  # cleaning again changes nothing


def test_deeply_nested_empty_tags_stop_after_a_few_rounds() -> None:
    html = "<div>" * 20 + "</div>" * 20 + "<p>Text</p>"
    assert "<p>Text</p>" in sanitize_html(html)

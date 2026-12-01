"""Configurable columns of the application list (Phase 4, batch C)."""

from datetime import date
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from organizer.applications.columns import (
    BUILTIN_COLUMNS,
    available_columns,
    default_keys,
    resolve_columns,
)
from organizer.applications.models import Channel
from organizer.applications.selectors import ApplicationFilters, application_list
from organizer.customfields.entities import Entity
from organizer.customfields.models import BuiltinFieldSetting
from organizer.customfields.types import FieldType
from organizer.jobs.models import EmploymentType, RemoteType
from tests.factories import ApplicationFactory, FieldDefinitionFactory, JobPostingFactory

pytestmark = pytest.mark.django_db

LIST = reverse("applications:list")


def keys(columns: Any) -> list[str]:
    return [column.key for column in columns]


# --- which columns -----------------------------------------------------------------------


def test_default_columns() -> None:
    available = available_columns()
    assert keys(resolve_columns([], available)) == [
        "title", "company", "stage", "applied", "salary", "location", "updated",
    ]  # fmt: skip


def test_chosen_columns_keep_their_order_and_title_comes_first() -> None:
    available = available_columns()
    chosen = resolve_columns(["stage", "nope", "company", "stage", "title"], available)
    # Unknown keys and duplicates are skipped; the locked title column leads.
    assert keys(chosen) == ["title", "stage", "company"]


def test_hidden_builtin_field_is_not_a_column_and_renamed_one_keeps_your_label() -> None:
    BuiltinFieldSetting.objects.create(
        entity=Entity.APPLICATION, field_name="channel", is_hidden=True
    )
    BuiltinFieldSetting.objects.create(
        entity=Entity.APPLICATION, field_name="applied_on", label_override="Sent on"
    )
    available = available_columns()
    assert "channel" not in available
    assert available["applied"].label == "Sent on"
    assert keys(resolve_columns(["channel"], available)) == keys(resolve_columns([], available))


def test_custom_field_columns() -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", show_in_table=True)
    FieldDefinitionFactory.create(key="team", label="Team", entity=Entity.POSTING)
    FieldDefinitionFactory.create(key="old", is_active=False)
    FieldDefinitionFactory.create(key="vibe", entity=Entity.COMPANY)  # not on the list

    available = available_columns()

    assert available["cf:referral"].label == "Referral"
    assert available["pcf:team"].label == "Team (job)"
    assert "cf:old" not in available
    assert not any("vibe" in key for key in available)
    # "Show in the list" adds the field to the default columns.
    assert default_keys(available)[-1] == "cf:referral"


# --- the page --------------------------------------------------------------------------


def test_list_shows_chosen_columns_with_custom_values(admin_client: Client) -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", field_type=FieldType.BOOLEAN)
    FieldDefinitionFactory.create(key="team", label="Team", entity=Entity.POSTING)
    application = ApplicationFactory.create(
        custom_data={"referral": True}, posting__custom_data={"team": "Platform"}
    )

    response = admin_client.get(LIST, {"cols": ["cf:referral", "pcf:team"]})

    assert keys(response.context["columns"]) == ["title", "cf:referral", "pcf:team"]
    assertContains(response, application.posting.title)
    assertContains(response, "Yes")
    assertContains(response, "Platform")
    # The chosen columns travel with the filter form (hidden inputs).
    assertContains(response, '<input type="hidden" name="cols" value="pcf:team" form="filters">')


def test_default_columns_are_not_written_into_the_filter_form(admin_client: Client) -> None:
    ApplicationFactory.create()
    response = admin_client.get(LIST)
    assertNotContains(response, 'name="cols" value="company" form="filters"')


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ({"type": FieldType.MONEY, "stored": 65000}, "65,000.00 EUR"),
        ({"type": FieldType.DATE, "stored": "2026-12-24"}, "24.12.2026"),
        ({"type": FieldType.URL, "stored": "https://acme.example"}, 'href="https://acme.example"'),
        ({"type": FieldType.EMAIL, "stored": "hr@acme.example"}, 'href="mailto:hr@acme.example"'),
        ({"type": FieldType.MULTI_CHOICE, "stored": ["de", "en"]}, "de, en"),
    ],
)
def test_custom_cells(admin_client: Client, value: dict[str, Any], shown: str) -> None:
    FieldDefinitionFactory.create(key="x", field_type=value["type"], choices=["de", "en"])
    ApplicationFactory.create(custom_data={"x": value["stored"]})
    assertContains(admin_client.get(LIST, {"cols": "cf:x"}), shown)


def test_empty_custom_cell_shows_a_dash(admin_client: Client) -> None:
    FieldDefinitionFactory.create(key="x")
    ApplicationFactory.create()
    response = admin_client.get(LIST, {"cols": "cf:x"})
    _application, cells = response.context["rows"][0]
    column, value = cells[1]  # cells[0] is the title
    assert column.key == "cf:x"
    assert value is None
    assertContains(response, '<span class="text-ink-subtle">—</span>')


def test_every_builtin_column_renders(admin_client: Client) -> None:
    ApplicationFactory.create(
        channel=Channel.REFERRAL,
        interest=4,
        follow_up_on=date(2026, 12, 24),
        posting=JobPostingFactory.create(
            employment_type=EmploymentType.FULL_TIME, remote_type=RemoteType.REMOTE, city=""
        ),
    )
    every = [column.key for column in BUILTIN_COLUMNS]

    response = admin_client.get(LIST, {"cols": every})

    assert keys(response.context["columns"]) == every
    for text in ("Referral", "4/5", "24.12.2026", "Full-time", "Remote"):
        assertContains(response, text)


def test_column_picker_lists_shown_columns_first(admin_client: Client) -> None:
    ApplicationFactory.create()
    response = admin_client.get(LIST, {"cols": ["stage", "company"]})
    picker = response.context["column_picker"]
    assert [(c.key, shown) for c, shown in picker[:4]] == [
        ("title", True), ("stage", True), ("company", True), ("applied", False),
    ]  # fmt: skip
    assertContains(response, 'id="columns-dialog"')


# --- sorting -----------------------------------------------------------------------------


def titles(sort: str) -> list[str]:
    return [a.posting.title for a in application_list(ApplicationFilters(sort=sort, status="all"))]


def test_sort_by_custom_number_sorts_numerically_and_empty_last() -> None:
    FieldDefinitionFactory.create(key="size", field_type=FieldType.NUMBER)
    for title, size in (("ten", 10), ("nine", 9), ("hundred", 100)):
        ApplicationFactory.create(posting__title=title, custom_data={"size": size})
    ApplicationFactory.create(posting__title="none")

    assert titles("cf:size") == ["nine", "ten", "hundred", "none"]
    assert titles("-cf:size") == ["hundred", "ten", "nine", "none"]


def test_sort_by_posting_custom_field() -> None:
    FieldDefinitionFactory.create(key="team", entity=Entity.POSTING)
    ApplicationFactory.create(posting__title="b", posting__custom_data={"team": "Web"})
    ApplicationFactory.create(posting__title="a", posting__custom_data={"team": "Data"})
    assert titles("pcf:team") == ["a", "b"]


def test_unknown_or_unsortable_sort_falls_back_to_default() -> None:
    first = ApplicationFactory.create(posting__title="first")
    ApplicationFactory.create(posting__title="second")
    first.save()  # updated most recently → first in the default order (-updated)
    assert titles("location") == ["first", "second"]  # location can't be sorted
    assert titles("cf:deleted") == ["first", "second"]


def test_custom_column_header_is_sortable(admin_client: Client) -> None:
    FieldDefinitionFactory.create(key="size", label="Size", field_type=FieldType.NUMBER)
    ApplicationFactory.create()
    response = admin_client.get(LIST, {"cols": "cf:size"})
    # Numbers sort descending on the first click (highest first).
    assertContains(response, "sort=-cf%3Asize")


# --- CSV text of each column (used by the export) -----------------------------------------


def test_column_text() -> None:
    FieldDefinitionFactory.create(key="referral", field_type=FieldType.BOOLEAN)
    FieldDefinitionFactory.create(key="team", entity=Entity.POSTING)
    application = ApplicationFactory.create(
        applied_on=date(2026, 11, 2),
        custom_data={"referral": False},
        posting=JobPostingFactory.create(title="Dev", city="Köln", remote_type=RemoteType.HYBRID,
                                         custom_data={"team": "Web"}),
    )  # fmt: skip
    available = available_columns()

    assert available["title"].text(application) == "Dev"
    assert available["applied"].text(application) == "2026-11-02"
    assert available["location"].text(application) == "Köln · Hybrid"
    assert available["follow_up"].text(application) == ""
    assert available["cf:referral"].text(application) == "No"
    assert available["pcf:team"].text(application) == "Web"
    application.custom_data = {}
    assert available["cf:referral"].text(application) == ""

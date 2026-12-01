"""CSV export of the application list (Phase 4, batch C)."""

import csv
import io

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from organizer.applications.views import PAGE_SIZE
from organizer.customfields.types import FieldType
from tests.factories import ApplicationFactory, FieldDefinitionFactory

pytestmark = pytest.mark.django_db

EXPORT = reverse("applications:export")


def read(response: object) -> list[list[str]]:
    content = response.content.decode("utf-8")  # type: ignore[attr-defined]
    assert content.startswith("﻿")  # the byte order mark for Excel
    return list(csv.reader(io.StringIO(content.removeprefix("﻿")), delimiter=";"))


def test_export_all_matching_rows_with_the_visible_columns(admin_client: Client) -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", field_type=FieldType.BOOLEAN)
    for number in range(PAGE_SIZE + 5):  # more than one page
        ApplicationFactory.create(posting__title=f"Job {number:02}", priority="high",
                                  custom_data={"referral": True})  # fmt: skip
    ApplicationFactory.create(posting__title="Low job", priority="low")

    response = admin_client.get(
        EXPORT, {"priority": "high", "cols": ["stage", "cf:referral"], "sort": "title"}
    )

    assert response["Content-Type"] == "text/csv; charset=utf-8"
    today = timezone.localdate()
    assert response["Content-Disposition"] == f'attachment; filename="applications-{today}.csv"'
    rows = read(response)
    assert rows[0] == ["Position", "Stage", "Referral"]
    assert len(rows) == 1 + PAGE_SIZE + 5  # every matching row, not one page
    assert rows[1][0] == "Job 00"  # in the chosen order
    assert rows[1][2] == "Yes"
    assert "Low job" not in {row[0] for row in rows}


def test_export_protects_against_formulas(admin_client: Client) -> None:
    ApplicationFactory.create(posting__title="=HYPERLINK(1)")
    rows = read(admin_client.get(EXPORT))
    assert rows[1][0] == "'=HYPERLINK(1)"


def test_export_query_count_does_not_grow_with_rows(admin_client: Client) -> None:
    every = ["company", "stage", "applied", "salary", "location", "priority", "interest",
             "channel", "source", "employment", "follow_up", "created", "updated"]  # fmt: skip

    def count() -> int:
        with CaptureQueriesContext(connection) as queries:
            admin_client.get(EXPORT, {"cols": every})
        return len(queries)

    ApplicationFactory.create()
    one = count()
    ApplicationFactory.create_batch(5)
    assert count() == one


def test_list_has_export_button_with_the_current_query(admin_client: Client) -> None:
    ApplicationFactory.create(priority="high")
    response = admin_client.get(reverse("applications:list"), {"priority": "high"})
    assert f'href="{EXPORT}?priority=high"' in response.content.decode()

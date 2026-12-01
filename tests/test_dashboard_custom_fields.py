"""Custom fields on the dashboard: dimensions, measures, insights (Phase 4, batch D)."""

from datetime import date, datetime, time, timedelta
from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from pytest_django.asserts import assertContains

from organizer.analytics import cache as dashboard_cache
from organizer.analytics.filters import FilterContext, Preset, period_for
from organizer.analytics.insights import build_insights
from organizer.analytics.performance import MIN_SAMPLE, Row
from organizer.analytics.widgets import WIDGETS, Links
from organizer.applications import services
from organizer.applications.models import Application
from organizer.customfields.entities import Entity
from organizer.customfields.types import FieldType
from tests.factories import ApplicationFactory, FieldDefinitionFactory, JobPostingFactory, stage

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()


def at(day: date) -> datetime:
    return min(timezone.make_aware(datetime.combine(day, time(10))), timezone.now())


def apply(custom: dict[str, Any] | None = None, posting: dict[str, Any] | None = None,
          answered: bool = False, interview: bool = False) -> Application:  # fmt: skip
    """An application sent 10 days ago, optionally answered (and interviewed) 5 days ago."""
    application = ApplicationFactory.build(
        posting=JobPostingFactory.create(custom_data=posting or {}),
        stage=stage("Applied"),
        custom_data=custom or {},
    )
    application = services.create_application(
        application, occurred_at=at(TODAY - timedelta(days=10))
    )
    if answered or interview:
        target = "Interviewing" if interview else "Screening"
        services.change_stage(application, stage(target), occurred_at=at(TODAY - timedelta(days=5)))
    return application


def ctx() -> FilterContext:
    return FilterContext(period=period_for(Preset.LAST_30_DAYS, today=TODAY), today=TODAY)


def build(key: str) -> dict[str, Any]:
    return WIDGETS[key].build(ctx(), Links({"range": "30d"}))


def sections(key: str) -> dict[str, dict[str, Row]]:
    return {s["title"]: {r.label: r for r in s["rows"]} for s in build(key)["sections"]}


# --- dimensions ------------------------------------------------------------------------


def test_choice_fields_group_the_sent_applications() -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", field_type=FieldType.BOOLEAN)
    FieldDefinitionFactory.create(
        key="vibe",
        label="Vibe",
        field_type=FieldType.SINGLE_CHOICE,
        choices=["Startup", "Corporate"],
        entity=Entity.POSTING,
    )
    apply({"referral": True}, {"vibe": "Startup"}, answered=True)
    apply({"referral": True}, {"vibe": "Corporate"}, interview=True)
    apply({"referral": False}, {"vibe": "Startup"})
    apply()

    result = sections("custom_fields")

    referral = result["Referral"]
    assert list(referral) == ["Yes", "No", "Not set"]  # most first, "Not set" last
    assert (referral["Yes"].sent, referral["Yes"].responded, referral["Yes"].interviewed) == (
        2, 2, 1,
    )  # fmt: skip
    assert referral["No"].response_rate == 0
    assert result["Vibe (job)"]["Startup"].sent == 2


def test_multi_choice_counts_each_choice() -> None:
    FieldDefinitionFactory.create(
        key="langs", label="Languages", field_type=FieldType.MULTI_CHOICE, choices=["de", "en"]
    )
    apply({"langs": ["de", "en"]}, answered=True)
    apply({"langs": ["en"]})
    languages = sections("custom_fields")["Languages"]
    assert (languages["en"].sent, languages["de"].sent) == (2, 1)
    assert languages["de"].response_rate == 1


def test_custom_fields_widget_empty_texts() -> None:
    assert "Add a choice" in build("custom_fields")["empty_text"]
    FieldDefinitionFactory.create(key="referral", field_type=FieldType.BOOLEAN)
    data = build("custom_fields")
    assert data["sections"] == []
    assert data["empty_text"] == "No applications sent in this period."


def test_text_and_inactive_fields_are_not_dimensions() -> None:
    FieldDefinitionFactory.create(key="notes_x", label="Notes", field_type=FieldType.TEXT)
    FieldDefinitionFactory.create(key="old", label="Old", field_type=FieldType.BOOLEAN,
                                  is_active=False)  # fmt: skip
    apply({"notes_x": "a", "old": True})
    assert build("custom_fields")["sections"] == []


def test_custom_fields_table_view() -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", field_type=FieldType.BOOLEAN)
    apply({"referral": True}, answered=True)
    table = build("custom_fields")["table"]
    assert table.headers[0] == "Field"
    assert table.rows[0] == ("Referral", "Yes", "1", "100%", "0%")


# --- measures --------------------------------------------------------------------------


def test_number_fields_are_averaged_per_outcome() -> None:
    FieldDefinitionFactory.create(key="size", label="Team size", field_type=FieldType.NUMBER)
    FieldDefinitionFactory.create(key="budget", label="Budget", field_type=FieldType.MONEY,
                                  entity=Entity.POSTING)  # fmt: skip
    FieldDefinitionFactory.create(key="fit", label="Fit", field_type=FieldType.RATING)
    apply({"size": 10, "fit": 5}, {"budget": 70000}, interview=True)
    apply({"size": 20, "fit": 4}, {"budget": 50000}, answered=True)
    apply({"size": 60, "fit": 1})
    apply({"size": True})  # an odd stored value is ignored, not counted as 1

    found = {m.title: m for m in build("custom_numbers")["measures"]}

    size = found["Team size"]
    assert (size.count, size.all_sent, size.responded, size.interviewed) == (3, "30", "15", "10")
    assert found["Budget (job)"].all_sent == "60,000.00 EUR"
    assert found["Fit"].responded == "4.5/5"


def test_measures_become_a_dot_plot_on_each_fields_own_scale() -> None:
    FieldDefinitionFactory.create(key="size", label="Team size", field_type=FieldType.NUMBER)
    FieldDefinitionFactory.create(key="fit", label="Fit", field_type=FieldType.RATING)
    apply({"size": 10, "fit": 5}, interview=True)
    apply({"size": 20, "fit": 4}, answered=True)
    apply({"size": 60, "fit": 3})
    found = {m.title: m for m in build("custom_numbers")["measures"]}

    size = found["Team size"]  # scale 10..60: averages 30, 15, 10
    assert (size.low, size.high) == ("10", "60")
    assert [m.position for m in size.markers] == [40, 10, 0]
    assert [m.label for m in size.markers] == ["All sent", "Got an answer", "Got an interview"]
    assert size.markers[1].classes == "bg-chart-1"
    assert size.span == (0, 40)  # the line from the leftmost to the rightmost dot

    fit = found["Fit"]  # ratings always use 1..5: averages 4, 4.5, 5
    assert (fit.low, fit.high) == ("1.0/5", "5.0/5")
    assert [m.position for m in fit.markers] == [75, 87.5, 100]


def test_measure_with_one_value_sits_in_the_middle_without_a_line() -> None:
    FieldDefinitionFactory.create(key="size", label="Team size", field_type=FieldType.NUMBER)
    apply({"size": 10})
    measure = build("custom_numbers")["measures"][0]
    assert measure.markers[0].position == 50  # smallest = largest: the middle
    assert measure.markers[1].position is None  # nobody answered: no dot
    assert measure.span is None


def test_dashboard_shows_the_dot_plot(admin_client: Client) -> None:
    FieldDefinitionFactory.create(key="size", label="Team size", field_type=FieldType.NUMBER)
    FieldDefinitionFactory.create(key="empty", label="Empty", field_type=FieldType.NUMBER)
    apply({"size": 10}, answered=True)
    apply({"size": 30})
    response = admin_client.get(reverse("analytics:dashboard"))
    assertContains(response, 'aria-label="Team size, Got an answer: 10"')
    assertContains(response, "No values yet in this period.")


def test_measure_without_values_shows_a_dash() -> None:
    FieldDefinitionFactory.create(key="size", label="Team size", field_type=FieldType.NUMBER)
    apply()
    data = build("custom_numbers")
    assert data["measures"][0].all_sent == "—"
    assert data["table"].rows[0] == ("Team size", "0", "—", "—", "—")


def test_custom_numbers_empty_without_fields() -> None:
    data = build("custom_numbers")
    assert data["measures"] == []
    assert "Add a number" in data["empty_text"]


# --- insights --------------------------------------------------------------------------


def test_insight_compares_the_answers_of_a_custom_field() -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", field_type=FieldType.BOOLEAN)
    for _ in range(MIN_SAMPLE):
        apply({"referral": True}, answered=True)
        apply({"referral": False})
    for _ in range(MIN_SAMPLE + 1):
        apply()  # "Not set" is never compared, even with the most applications

    texts = [insight.text for insight in build_insights(ctx(), Links())]

    assert any(text.startswith("Referral “Yes” has a clearly higher response rate than “No”")
               for text in texts)  # fmt: skip
    assert not any("Not set" in text for text in texts)


def test_no_custom_insights_without_sent_applications() -> None:
    FieldDefinitionFactory.create(key="referral", field_type=FieldType.BOOLEAN)
    assert build_insights(ctx(), Links()) == []


# --- page and cache --------------------------------------------------------------------


def test_dashboard_shows_the_new_widgets(admin_client: Client) -> None:
    FieldDefinitionFactory.create(key="referral", label="Referral", field_type=FieldType.BOOLEAN)
    FieldDefinitionFactory.create(key="size", label="Team size", field_type=FieldType.NUMBER)
    apply({"referral": True, "size": 12})
    response = admin_client.get("/")
    assertContains(response, "Performance by your fields")
    assertContains(response, "Your numbers")
    assertContains(response, "Team size")


def test_changing_a_custom_field_invalidates_the_dashboard_cache() -> None:
    cache.clear()
    before = dashboard_cache.data_version()
    FieldDefinitionFactory.create(key="referral", field_type=FieldType.BOOLEAN)
    assert dashboard_cache.data_version() > before

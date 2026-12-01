"""Lines over time: sparklines in the KPI tiles and the responses line chart."""

from datetime import date, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains

from organizer.analytics import trends
from organizer.analytics.filters import FilterContext, Period, Preset, period_for
from organizer.analytics.metrics import REGISTRY
from organizer.analytics.widgets import Links, format_value, tile
from organizer.applications import services
from organizer.applications.models import EventKind
from tests.factories import stage
from tests.test_dashboard import TODAY, apply, at, build, days_ago, last_30_days

pytestmark = pytest.mark.django_db


# --- geometry (no database needed, but cheap enough to keep in one file) --------------------


def test_points_sit_in_the_middle_of_equal_bands() -> None:
    assert [trends.band_x(i, 4) for i in range(4)] == [12.5, 37.5, 62.5, 87.5]


def test_tooltips_near_the_edges_open_inwards() -> None:
    assert [trends.tooltip_align(i, 8) for i in range(8)] == [
        *["left"] * 2,
        *["center"] * 4,
        *["right"] * 2,
    ]


def test_scale_y_puts_zero_at_the_bottom_and_top_at_the_top() -> None:
    assert trends.scale_y(0, 10) == 100
    assert trends.scale_y(10, 10) == 0
    assert trends.scale_y(5, 10, padding=10) == 50
    assert trends.scale_y(None, 10) is None
    assert trends.scale_y(0, 0) == 100  # nothing at all: a flat line, not a crash


def test_svg_path_lifts_the_pen_at_gaps() -> None:
    points = [
        trends.Point(10, 50, "a", "1"),
        trends.Point(30, 40, "b", "2"),
        trends.Point(50, None, "c", "—"),
        trends.Point(70, 20, "d", "3"),
    ]
    assert trends.svg_path(points) == "M10.00 50.00 L30.00 40.00 M70.00 20.00"


def test_day_range() -> None:
    october = Period(date(2026, 10, 2), date(2026, 10, 31))
    assert trends.day_range(october) == f"2 Oct {trends.EN_DASH} 31 Oct"
    assert trends.day_range(Period(date(2026, 11, 5), date(2026, 11, 5))) == "5 Nov"
    assert trends.day_range(Period(None, date(2026, 11, 5))) == "5 Nov"


@pytest.mark.parametrize(
    ("highest", "top", "ticks"),
    [
        (0, 1, [0, 1]),  # nothing yet: still a usable axis
        (3, 3, [0, 1, 2, 3]),
        (7, 8, [0, 2, 4, 6, 8]),
        (40, 40, [0, 10, 20, 30, 40]),
        (45, 60, [0, 20, 40, 60]),
        (95, 100, [0, 20, 40, 60, 80, 100]),  # no step gives <= 4: the biggest one is used
    ],
)
def test_nice_top(highest: int, top: int, ticks: list[int]) -> None:
    assert trends.nice_top(highest) == (top, ticks)


def test_line_chart_shares_one_axis_and_labels_the_line_ends() -> None:
    chart = trends.line_chart(["1 Nov", "8 Nov"], [("Responses", [2, 4]), ("Interviews", [0, 1])])
    responses, interviews = chart["series"]
    assert (responses.stroke, responses.fill) == ("stroke-chart-1", "bg-chart-1")
    assert interviews.stroke == "stroke-chart-2"  # colour by series, fixed order
    assert responses.end.y == 0 and interviews.end.y == 75  # both on the 0..4 axis
    assert responses.show_end_label and interviews.show_end_label
    assert chart["ticks"][0] == ("4", 0)  # top tick first
    first_week = chart["columns"][0]
    assert first_week.label == "1 Nov"
    assert [point.text for _, point in first_week.values] == ["2", "0"]


def test_line_chart_drops_end_labels_when_lines_end_close_together() -> None:
    chart = trends.line_chart(["1 Nov"], [("Responses", [4]), ("Interviews", [4])])
    assert not any(s.show_end_label for s in chart["series"])


# --- sparklines --------------------------------------------------------------------------


def test_spark_periods_end_with_the_period_and_the_one_it_is_compared_with() -> None:
    period = period_for(Preset.LAST_30_DAYS, today=TODAY)
    periods = trends.spark_periods(period)
    assert len(periods) == trends.SPARK_POINTS
    assert periods[-1] == period
    assert periods[-2] == period.previous()
    assert all(p.days == 30 for p in periods)


def test_all_time_sparkline_uses_30_day_periods() -> None:
    periods = trends.spark_periods(Period(None, TODAY))
    assert periods[-1] == Period(TODAY - timedelta(days=29), TODAY)


def test_sparkline_follows_the_metric_period_by_period() -> None:
    answered = apply(days_ago(5))
    services.change_stage(answered, stage("Screening"), occurred_at=at(days_ago(2)))
    apply(days_ago(5))
    apply(days_ago(40))
    spark = trends.sparkline(REGISTRY["response_rate"], last_30_days(), format_value)
    assert spark is not None
    # The periods before the first application are left out: 2 points remain.
    assert [p.text for p in spark.points] == ["0%", "50%"]
    assert spark.last.note == "1 of 2"
    assert spark.last.y == trends.SPARK_PADDING  # the highest value touches the top
    assert spark.path.startswith("M")
    assert spark.summary.startswith("Trend: 0% (")


def test_no_sparkline_for_snapshots_or_too_little_data() -> None:
    apply(days_ago(5))
    assert trends.sparkline(REGISTRY["active_pipeline"], last_30_days(), format_value) is None
    # Only one period with applications: a line needs at least two points.
    assert trends.sparkline(REGISTRY["applications_sent"], last_30_days(), format_value) is None


def test_count_sparkline_has_no_note() -> None:
    apply(days_ago(5))
    apply(days_ago(40))
    spark = trends.sparkline(REGISTRY["applications_sent"], last_30_days(), format_value)
    assert spark is not None
    assert [(p.text, p.note) for p in spark.points] == [("1", ""), ("1", "")]


def test_kpi_tiles_carry_the_sparkline_and_the_table_its_values() -> None:
    apply(days_ago(5))
    apply(days_ago(40))
    assert tile("applications_sent", last_30_days(), Links()).sparkline is not None
    rows = {row[0]: row for row in build("kpis")["table"].rows}
    assert rows["Applications sent"][4] == "1 · 1"
    assert rows["Active pipeline"][4] == ""


def test_dashboard_shows_sparklines(admin_client: Client) -> None:
    apply(days_ago(5))
    apply(days_ago(40))
    response = admin_client.get(reverse("analytics:dashboard"))
    assertContains(response, 'aria-label="Trend: 1 (')


# --- responses & interviews per week ------------------------------------------------------


def test_responses_widget_counts_by_the_week_the_answer_came() -> None:
    # Applied long ago (outside the period), answered and invited within it: counted.
    old = apply(days_ago(60))
    services.change_stage(old, stage("Screening"), occurred_at=at(days_ago(10)))
    services.change_stage(old, stage("Interviewing"), occurred_at=at(days_ago(3)))
    # An "Email received" entry is a response too.
    emailed = apply(days_ago(20))
    services.add_event(
        emailed, kind=EventKind.EMAIL_RECEIVED, summary="Reply", occurred_at=at(days_ago(3))
    )
    # Answered before the period: not counted.
    early = apply(days_ago(80))
    services.change_stage(early, stage("Screening"), occurred_at=at(days_ago(50)))

    data = build("responses")
    rows = {week: (responses, interviews) for week, responses, interviews in data["table"].rows}
    assert sum(int(r) for r, _ in rows.values()) == 2
    assert sum(int(i) for _, i in rows.values()) == 1
    this_week = trends.monday(days_ago(3))
    assert rows[f"{this_week.day} {this_week:%b}"] == ("1", "1")
    assert [s.label for s in data["series"]] == ["Responses", "Interviews"]


def test_responses_widget_is_empty_without_answers(admin_client: Client) -> None:
    apply(days_ago(5))
    data = build("responses")
    assert data["series"] == [] and data["table"].rows == []
    response = admin_client.get(reverse("analytics:dashboard"))
    assertContains(response, "No responses or interviews in this period.")


def test_dashboard_shows_the_responses_chart(admin_client: Client) -> None:
    answered = apply(days_ago(9))
    services.change_stage(answered, stage("Screening"), occurred_at=at(days_ago(2)))
    response = admin_client.get(reverse("analytics:dashboard"))
    assertContains(response, "Responses &amp; interviews per week")
    assertContains(response, "stroke-chart-1")
    assertContains(response, "Week of ")


def test_all_time_responses_start_at_the_first_answer() -> None:
    answered = apply(days_ago(9))
    services.change_stage(answered, stage("Screening"), occurred_at=at(days_ago(2)))
    ctx = FilterContext(period=Period(None, TODAY), today=TODAY)
    data = build("responses", ctx)
    first_week = trends.monday(days_ago(2))
    assert data["table"].rows[0][0] == f"{first_week.day} {first_week:%b}"

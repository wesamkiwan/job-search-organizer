"""Lines over time: the sparklines in the KPI tiles and the line chart.

How a line is drawn without a chart library (see ADR 0007): Python turns the values into
points in a 0..100 by 0..100 box, and the template draws them as an inline SVG path with
viewBox="0 0 100 100" and preserveAspectRatio="none", so the box stretches to whatever
size the card has. vector-effect="non-scaling-stroke" keeps the line exactly 2px thick
while the box stretches. Round dots are NOT drawn in the SVG (a stretched circle becomes
an ellipse); they are small HTML spans placed at the same x/y percentages.

Every point sits in the middle of an equal "band" (x = (i + 0.5) / n), like the columns
of a column chart. The hover zones are then simply n equal-width boxes side by side, one
per point, each with its own tooltip: the reader aims at a date, never at a 2px line.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from .filters import FilterContext, Period
from .metrics import Metric, MetricResult, Unit

SPARK_POINTS = 12  # current period + the 11 before it
ALL_TIME_DAYS = 30  # "all time" has no length: its sparkline shows 30-day periods
SPARK_PADDING = 10  # keep the line (and its end dot) inside the tile: y in 10..90
EN_DASH = "\N{EN DASH}"  # between two dates; written by name so it can't be mistaken for "-"


@dataclass(frozen=True)
class Point:
    """One point of a line: where it is (in % of the box) and what it says."""

    x: float  # 0..100 from the left: the middle of the point's band
    y: float | None  # 0..100 from the top; None = no value here (the line has a gap)
    label: str  # what the point is about, e.g. "2 Oct - 31 Oct" (with an en dash)
    text: str  # the value as shown, e.g. "58%"
    note: str = ""  # a quieter detail, e.g. "7 of 12"
    align: str = "center"  # where the tooltip opens: "left", "center" or "right"


def band_x(index: int, count: int) -> float:
    return (index + 0.5) / count * 100


def tooltip_align(index: int, count: int) -> str:
    """Tooltips near the card's edges open inwards, so the card doesn't cut them off."""
    if index < count / 4:
        return "left"
    if index >= count * 3 / 4:
        return "right"
    return "center"


def scale_y(value: float | None, top: float, padding: float = 0) -> float | None:
    """A value → its y in the box: 0 at the bottom, `top` at the top (SVG y grows down)."""
    if value is None:
        return None
    usable = 100 - 2 * padding
    return round(100 - padding - (value / (top or 1)) * usable, 2)


def svg_path(points: Sequence[Point]) -> str:
    """The SVG path data: "M" moves the pen, "L" draws a line to the next point. After a
    point without a value the pen is lifted, so a gap stays a gap (no fake line across)."""
    commands: list[str] = []
    pen_down = False
    for point in points:
        if point.y is None:
            pen_down = False
            continue
        commands.append(f"{'L' if pen_down else 'M'}{point.x:.2f} {point.y:.2f}")
        pen_down = True
    return " ".join(commands)


def day_range(period: Period) -> str:
    """'2 Oct - 31 Oct' (en dash), or just '5 Nov' for a single day. Day without a leading zero."""
    end = f"{period.end.day} {period.end:%b}"
    if period.start is None or period.start == period.end:
        return end
    return f"{period.start.day} {period.start:%b} {EN_DASH} {end}"


# --- sparklines --------------------------------------------------------------------------


@dataclass(frozen=True)
class Sparkline:
    points: list[Point]
    path: str

    @property
    def last(self) -> Point:
        """The current period: drawn as a dot in the accent colour."""
        return self.points[-1]

    @property
    def summary(self) -> str:
        """A screen reader's version of the line: first and last value."""
        first, last = self.points[0], self.last
        return f"Trend: {first.text} ({first.label}) to {last.text} ({last.label})"


def spark_periods(period: Period, count: int = SPARK_POINTS) -> list[Period]:
    """The period and the periods of the same length before it, oldest first. For 'last
    30 days' that is twelve 30-day periods: the last one IS the tile's period, the one
    before it is the period the tile compares with."""
    length = period.days or ALL_TIME_DAYS
    end = period.end
    periods = []
    for _ in range(count):
        start = end - timedelta(days=length - 1)
        periods.append(Period(start, end))
        end = start - timedelta(days=1)
    return periods[::-1]


def _is_empty(result: MetricResult) -> bool:
    """No data: an unknown value, or 0 applications (before you started searching)."""
    return result.value is None or (result.unit == Unit.COUNT and not result.value)


def sparkline(
    metric: Metric, ctx: FilterContext, format_value: Callable[[MetricResult], str]
) -> Sparkline | None:
    """The metric for each of the last 12 periods, as a small line. None for snapshots
    ("right now" numbers have no history) and when fewer than 2 periods have data.

    It simply calls the metric function once per period, so the line can never disagree
    with the number in the tile. That is ~2 small queries per period; the dashboard's
    cache keeps them until your data changes.
    """
    if not metric.comparable:
        return None
    results = [
        (period, metric.compute(replace(ctx, period=period)))
        for period in spark_periods(ctx.period)
    ]
    while results and _is_empty(results[0][1]):  # drop the time before you started
        results.pop(0)
    if sum(result.value is not None for _, result in results) < 2:
        return None
    top = max(result.value or 0 for _, result in results)  # the baseline stays at 0
    count = len(results)
    points = [
        Point(
            x=band_x(i, count),
            y=scale_y(result.value, top, SPARK_PADDING),
            label=day_range(period),
            text=format_value(result),
            note=(
                f"{result.numerator} of {result.denominator}"
                if result.unit == Unit.PERCENT and result.denominator
                else ""
            ),
            align=tooltip_align(i, count),
        )
        for i, (period, result) in enumerate(results)
    ]
    return Sparkline(points, svg_path(points))


# --- the line chart ------------------------------------------------------------------------

# Full class names, so Tailwind finds them (see widgets.SLOT_CLASSES).
STROKE_CLASSES = ("stroke-chart-1", "stroke-chart-2", "stroke-chart-3")
FILL_CLASSES = ("bg-chart-1", "bg-chart-2", "bg-chart-3")
MIN_LABEL_GAP = 12  # end labels closer than this (in % of the height) would collide


@dataclass(frozen=True)
class Series:
    label: str
    slot: int  # colour slot 1..3, fixed per series (never by rank)
    points: list[Point]
    path: str
    show_end_label: bool = True

    @property
    def stroke(self) -> str:
        return STROKE_CLASSES[self.slot - 1]

    @property
    def fill(self) -> str:
        return FILL_CLASSES[self.slot - 1]

    @property
    def end(self) -> Point:
        return self.points[-1]


@dataclass(frozen=True)
class Column:
    """One x position (e.g. a week): its hover zone with every series' value there."""

    label: str
    x: float
    align: str
    values: list[tuple["Series", Point]]


def nice_top(highest: float) -> tuple[float, list[float]]:
    """A round top for the y axis and its gridlines: 7 → (8, [0, 2, 4, 6, 8])."""
    highest = max(highest, 1)
    magnitude = 10 ** (len(str(int(highest))) - 1)
    for step in (magnitude / 10, magnitude / 5, magnitude / 2, magnitude, magnitude * 2):
        if step >= 1 and highest / step <= 4:
            break
    top = -(-highest // step) * step  # round up to a whole step
    return top, [step * i for i in range(int(top / step) + 1)]


def line_chart(
    labels: Sequence[str], series: Sequence[tuple[str, Sequence[int]]]
) -> dict[str, Any]:
    """Counts per x position (e.g. per week) for 1-3 series on ONE shared y axis."""
    top, ticks = nice_top(max((max(values, default=0) for _, values in series), default=0))
    count = len(labels)
    built = []
    for slot, (name, values) in enumerate(series, start=1):
        points = [
            Point(
                band_x(i, count), scale_y(v, top), labels[i], str(v), name, tooltip_align(i, count)
            )
            for i, v in enumerate(values)
        ]
        built.append(Series(name, slot, points, svg_path(points)))
    ends = [s.end.y or 0 for s in built]
    if any(abs(a - b) < MIN_LABEL_GAP for i, a in enumerate(ends) for b in ends[i + 1 :]):
        # Lines that end close together: no end labels (nudging them apart would detach
        # them from their lines); the legend and the tooltips carry the names instead.
        built = [replace(s, show_end_label=False) for s in built]
    columns = [
        Column(label, band_x(i, count), tooltip_align(i, count), [(s, s.points[i]) for s in built])
        for i, label in enumerate(labels)
    ]
    return {
        "series": built,
        "columns": columns,
        "ticks": [(f"{tick:g}", scale_y(tick, top)) for tick in reversed(ticks)],
        "label_every": max(1, -(-count // 9)),  # at most ~9 date labels (ceil)
    }


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())

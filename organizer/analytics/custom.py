"""Your custom fields on the dashboard (Phase 4, batch D).

  - Choice fields (single choice, yes / no, multiple choice) are DIMENSIONS: the sent
    applications are grouped by their answer, with the same response and interview rates
    as "Performance by source". A multiple-choice field counts an application once for
    each choice it has.
  - Number fields (number, money, rating) are MEASURES: their average over all sent
    applications, compared with the ones that got an answer and an interview.

Fields of applications and of job postings both count (the posting's are marked
"(job)"). Inactive fields are left out. Grouping happens in Python: values live in JSON,
and a person's few hundred applications are quick to go through.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from statistics import mean
from typing import Any

from organizer.core.models import UserSettings
from organizer.customfields.entities import Entity
from organizer.customfields.models import FieldDefinition
from organizer.customfields.types import FieldType
from organizer.customfields.values import definitions_for, display_text

from . import metrics
from .filters import FilterContext
from .performance import MIN_SAMPLE, ROW_HEADERS, Row
from .widgets import Links, Table, widget

NOT_SET = "Not set"


@dataclass(frozen=True)
class FieldRef:
    """A custom field and where its values are, seen from an application."""

    definition: FieldDefinition
    path: str  # "custom_data" or "posting__custom_data"
    title: str  # the label, "(job)" added for postings

    @property
    def lookup(self) -> str:
        return f"{self.path}__{self.definition.key}"


def _fields(*types: str) -> list[FieldRef]:
    refs = []
    for entity, path, suffix in (
        (Entity.APPLICATION, "custom_data", ""),
        (Entity.POSTING, "posting__custom_data", " (job)"),
    ):
        for definition in definitions_for(entity).filter(field_type__in=types):
            refs.append(FieldRef(definition, path, definition.label + suffix))
    return refs


def dimension_fields() -> list[FieldRef]:
    return _fields(FieldType.SINGLE_CHOICE, FieldType.BOOLEAN, FieldType.MULTI_CHOICE)


def measure_fields() -> list[FieldRef]:
    return _fields(FieldType.NUMBER, FieldType.MONEY, FieldType.RATING)


def _labels_of(ref: FieldRef, stored: Any) -> list[str]:
    """The group label(s) an application falls into for this field."""
    if stored is None or stored == "" or stored == []:
        return [NOT_SET]
    if ref.definition.field_type == FieldType.BOOLEAN:
        return [{True: "Yes", False: "No"}.get(stored, str(stored))]
    if isinstance(stored, list):
        return [str(choice) for choice in stored]
    return [str(stored)]


def dimension_rows(ctx: FilterContext, ref: FieldRef) -> list[Row]:
    """The sent applications grouped by this field's answer, with their rates."""
    responded = set(metrics.responded(ctx).values_list("pk", flat=True))
    interviewed = set(metrics.interviewed(ctx).values_list("pk", flat=True))
    groups: dict[str, set[int]] = defaultdict(set)
    for pk, stored in ctx.sent().values_list("pk", ref.lookup):
        for label in _labels_of(ref, stored):
            groups[label].add(pk)
    rows = [
        Row(label, len(ids), len(ids & responded), len(ids & interviewed))
        for label, ids in groups.items()
    ]
    # Most applications first; "Not set" always last (it's not an answer).
    return sorted(rows, key=lambda row: (row.label == NOT_SET, -row.sent, row.label))


@widget(
    "custom_fields",
    "Performance by your fields",
    "Your choice and yes / no fields: which answers go with more responses and interviews?",
    "performance.html",
    size="full",
)
def custom_fields(ctx: FilterContext, links: Links) -> dict[str, Any]:
    refs = dimension_fields()
    sections = []
    table_rows = []
    if not refs:
        empty = (
            "Add a choice or yes / no field under Settings → Fields to compare its answers here."
        )
    else:
        empty = "No applications sent in this period."
        if ctx.sent().exists():
            for ref in refs:
                rows = dimension_rows(ctx, ref)
                sections.append({"title": ref.title, "rows": rows})
                table_rows += [(ref.title, *row.table_row()) for row in rows]
    return {
        "sections": sections,
        "empty_text": empty,
        "min_sample": MIN_SAMPLE,
        "table": Table(("Field", *ROW_HEADERS), table_rows),
    }


# --- measures --------------------------------------------------------------------------


# The three averages of a measure, in a fixed order = fixed colour (slot 0 = neutral grey:
# "all sent" is the reference the other two are compared with).
MARKER_LABELS = ("All sent", "Got an answer", "Got an interview")
MARKER_CLASSES = ("bg-ink-subtle", "bg-chart-1", "bg-chart-2")


@dataclass(frozen=True)
class Marker:
    """One dot of the dot plot: an average and where it sits on the field's scale."""

    slot: int  # 0, 1, 2: index into MARKER_LABELS / MARKER_CLASSES
    text: str  # the average, formatted ("—" without values)
    position: float | None  # 0..100 along the row; None = no value, no dot

    @property
    def label(self) -> str:
        return MARKER_LABELS[self.slot]

    @property
    def classes(self) -> str:
        return MARKER_CLASSES[self.slot]


@dataclass(frozen=True)
class Measure:
    title: str
    count: int  # sent applications that have a value
    markers: tuple[Marker, ...]  # always 3, in MARKER_LABELS order
    low: str = ""  # the left end of the scale, formatted (smallest value, or 1/5)
    high: str = ""  # the right end (largest value, or 5/5)

    @property
    def all_sent(self) -> str:
        return self.markers[0].text

    @property
    def responded(self) -> str:
        return self.markers[1].text

    @property
    def interviewed(self) -> str:
        return self.markers[2].text

    @property
    def span(self) -> tuple[float, float] | None:
        """The line that joins the leftmost and the rightmost dot: (left, width) in %."""
        positions = [m.position for m in self.markers if m.position is not None]
        if len(positions) < 2:
            return None
        return min(positions), round(max(positions) - min(positions), 2)


def _format(definition: FieldDefinition, number: float, currency: str) -> str:
    if definition.field_type == FieldType.RATING:
        return f"{number:.1f}/5"
    text = display_text(definition, Decimal(str(round(number, 2))))
    return f"{text} {currency}" if definition.field_type == FieldType.MONEY else text


def _scale(definition: FieldDefinition, values: list[float]) -> tuple[float, float]:
    """The row's scale: 1-5 for ratings, else from your smallest to your largest value.
    Each field has its own unit, so each row has its own scale (written at both ends)."""
    if definition.field_type == FieldType.RATING:
        return 1.0, 5.0
    return min(values), max(values)


def _marker(slot: int, values: list[float], scale: tuple[float, float], text: str) -> Marker:
    """The average of `values` as a dot on the scale (the middle if all values are equal)."""
    if not values:
        return Marker(slot, "—", None)
    low, high = scale
    position = 50.0 if high == low else (mean(values) - low) / (high - low) * 100
    return Marker(slot, text, round(position, 2))


def measures(ctx: FilterContext) -> list[Measure]:
    responded = set(metrics.responded(ctx).values_list("pk", flat=True))
    interviewed = set(metrics.interviewed(ctx).values_list("pk", flat=True))
    currency = UserSettings.load().default_currency
    result = []
    for ref in measure_fields():
        values = [
            (pk, float(stored))
            for pk, stored in ctx.sent().values_list("pk", ref.lookup)
            if isinstance(stored, int | float) and not isinstance(stored, bool)
        ]
        definition = ref.definition
        if not values:
            result.append(Measure(ref.title, 0, tuple(Marker(i, "—", None) for i in range(3))))
            continue
        scale = _scale(definition, [v for _, v in values])
        groups = (
            [v for _, v in values],
            [v for pk, v in values if pk in responded],
            [v for pk, v in values if pk in interviewed],
        )
        markers = tuple(
            _marker(slot, group, scale, _format(definition, mean(group), currency) if group else "")
            for slot, group in enumerate(groups)
        )
        result.append(
            Measure(
                ref.title,
                len(values),
                markers,
                _format(definition, scale[0], currency),
                _format(definition, scale[1], currency),
            )
        )
    return result


@widget(
    "custom_numbers",
    "Your numbers",
    "Averages of your number, money and rating fields: all sent applications compared "
    "with the ones that got an answer or an interview. Each row has its own scale.",
    "measures.html",
)
def custom_numbers(ctx: FilterContext, links: Links) -> dict[str, Any]:
    found = measures(ctx)
    return {
        "measures": found,
        "empty_text": "Add a number, money or rating field under Settings → Fields to see "
        "its averages here.",
        "table": Table(
            ("Field", "With a value", "All sent", "Got an answer", "Got an interview"),
            [(m.title, str(m.count), m.all_sent, m.responded, m.interviewed) for m in found],
        ),
    }

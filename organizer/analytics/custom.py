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


@dataclass(frozen=True)
class Measure:
    title: str
    count: int  # sent applications that have a value
    all_sent: str  # the averages, formatted ("—" without values)
    responded: str
    interviewed: str


def _average(definition: FieldDefinition, values: list[Any], currency: str) -> str:
    if not values:
        return "—"
    average = mean(float(value) for value in values)
    if definition.field_type == FieldType.RATING:
        return f"{average:.1f}/5"
    text = display_text(definition, Decimal(str(round(average, 2))))
    return f"{text} {currency}" if definition.field_type == FieldType.MONEY else text


def measures(ctx: FilterContext) -> list[Measure]:
    responded = set(metrics.responded(ctx).values_list("pk", flat=True))
    interviewed = set(metrics.interviewed(ctx).values_list("pk", flat=True))
    currency = UserSettings.load().default_currency
    result = []
    for ref in measure_fields():
        values = [
            (pk, stored)
            for pk, stored in ctx.sent().values_list("pk", ref.lookup)
            if isinstance(stored, int | float) and not isinstance(stored, bool)
        ]
        definition = ref.definition
        result.append(
            Measure(
                ref.title,
                len(values),
                _average(definition, [v for _, v in values], currency),
                _average(definition, [v for pk, v in values if pk in responded], currency),
                _average(definition, [v for pk, v in values if pk in interviewed], currency),
            )
        )
    return result


@widget(
    "custom_numbers",
    "Your numbers",
    "Averages of your number, money and rating fields: all sent applications, and the "
    "ones that got an answer or an interview.",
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

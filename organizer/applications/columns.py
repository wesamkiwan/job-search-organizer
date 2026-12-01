"""The columns the application list can show: built-in ones and your custom fields.

A registry, like the dashboard's widgets. Each Column says
  - its key (used in the URL: ?cols=company&cols=cf:referral) and its label,
  - how to sort by it (a database expression), or None if it can't be sorted,
  - which built-in field it shows, so a field you hid under Settings → Fields isn't
    offered as a column and a renamed field keeps your name,
  - its value as plain text, for the CSV export.
How a cell LOOKS is decided by the template (partials/application_cell.html).

Custom fields of applications get the key "cf:<key>", those of the job posting
"pcf:<key>". The list of columns is built per request, because custom fields and
settings can change at any time.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from django.db.models import F
from django.db.models.fields.json import KeyTransform
from django.db.models.functions import Coalesce, Lower

from organizer.customfields.entities import Entity
from organizer.customfields.models import FieldDefinition
from organizer.customfields.services import BuiltinField, builtin_field_overview
from organizer.customfields.values import DisplayValue, definitions_for, display_text, read_values

from .models import Application

CUSTOM_PREFIX = "cf:"  # a custom field of the application
POSTING_CUSTOM_PREFIX = "pcf:"  # a custom field of the job posting


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    sort: Any = None  # an expression for order_by(), or None = not sortable
    first_desc: bool = False  # the first click sorts descending (newest / highest first)
    builtin: tuple[str, str] | None = None  # (entity, field name) for the field settings
    locked: bool = False  # always shown, can't be removed (the job title)
    definition: FieldDefinition | None = None  # set for custom field columns
    text: Callable[[Application], str] = lambda application: ""

    @property
    def is_custom(self) -> bool:
        return self.definition is not None

    @property
    def sortable(self) -> bool:
        # A property for templates: {% if column.sortable %} (a template would try to call
        # a database expression if we asked it about column.sort directly).
        return self.sort is not None

    def display(self, application: Application) -> DisplayValue | None:
        """A custom column's value for this row, ready to show (None if empty)."""
        if self.definition is None:
            return None
        record = application.posting if self.key.startswith(POSTING_CUSTOM_PREFIX) else application
        values = read_values(record, [self.definition])
        if self.definition.key not in values:
            return None
        value = values[self.definition.key]
        return DisplayValue(
            self.definition.label,
            self.definition.field_type,
            value,
            display_text(self.definition, value),
        )


def _date(value: Any) -> str:
    return value.isoformat() if value else ""


def _location(application: Application) -> str:
    """ "Berlin · Hybrid", "Berlin", "Remote" or ""."""
    posting = application.posting
    parts = [posting.city or posting.location_text, str(posting.get_remote_type_display())]
    return " · ".join(part for part in parts if part)


# Built-in columns, in the order the column picker shows them.
BUILTIN_COLUMNS: tuple[Column, ...] = (
    Column("title", "Position", Lower("posting__title"), locked=True,
           text=lambda a: a.posting.title),
    Column("company", "Company",
           Coalesce(Lower("posting__company__name"), Lower("posting__company_name_raw")),
           builtin=(Entity.POSTING, "company"), text=lambda a: a.posting.company_display),
    Column("stage", "Stage", F("stage__order"), builtin=(Entity.APPLICATION, "stage"),
           text=lambda a: a.stage.name),
    Column("applied", "Applied", F("applied_on"), first_desc=True,
           builtin=(Entity.APPLICATION, "applied_on"), text=lambda a: _date(a.applied_on)),
    Column("salary", "Salary", F("salary_expectation"), first_desc=True,
           builtin=(Entity.APPLICATION, "salary_expectation"),
           text=lambda a: a.salary_expectation_display),
    Column("location", "Location", builtin=(Entity.POSTING, "city"), text=_location),
    Column("priority", "Priority", builtin=(Entity.APPLICATION, "priority"),
           text=lambda a: str(a.get_priority_display())),
    Column("interest", "Interest", F("interest"), first_desc=True,
           builtin=(Entity.APPLICATION, "interest"),
           text=lambda a: str(a.interest) if a.interest else ""),
    Column("channel", "Channel", builtin=(Entity.APPLICATION, "channel"),
           text=lambda a: str(a.get_channel_display())),
    Column("source", "Source", Lower("posting__source__name"),
           builtin=(Entity.POSTING, "source"), text=lambda a: a.posting.source.name),
    Column("employment", "Employment", builtin=(Entity.POSTING, "employment_type"),
           text=lambda a: str(a.posting.get_employment_type_display())),
    Column("follow_up", "Follow up on", F("follow_up_on"),
           builtin=(Entity.APPLICATION, "follow_up_on"), text=lambda a: _date(a.follow_up_on)),
    Column("created", "Added", F("created_at"), first_desc=True,
           text=lambda a: _date(a.created_at.date())),
    Column("updated", "Updated", F("updated_at"), first_desc=True,
           text=lambda a: _date(a.updated_at.date())),
)  # fmt: skip

# Shown when the URL names no columns (and no saved view is the default).
DEFAULT_KEYS = ("title", "company", "stage", "applied", "salary", "location", "updated")


def _custom_columns(entity: str, prefix: str, label_suffix: str) -> list[Column]:
    path = "custom_data" if entity == Entity.APPLICATION else "posting__custom_data"
    columns = []
    for definition in definitions_for(entity):
        columns.append(
            Column(
                key=prefix + definition.key,
                label=definition.label + label_suffix,
                # Sorting by a value inside the JSON: KeyTransform reads custom_data -> key.
                # SQLite and PostgreSQL both compare numbers as numbers and texts as texts.
                sort=KeyTransform(definition.key, path),
                first_desc=definition.spec.is_number,
                definition=definition,
                text=_custom_text(prefix + definition.key, definition),
            )
        )
    return columns


def _custom_text(key: str, definition: FieldDefinition) -> Callable[[Application], str]:
    def text(application: Application) -> str:
        record = application.posting if key.startswith(POSTING_CUSTOM_PREFIX) else application
        values = read_values(record, [definition])
        return display_text(definition, values[definition.key]) if values else ""

    return text


def available_columns() -> dict[str, Column]:
    """Every column that can be shown now, by key, in picker order.

    Built-in columns of hidden fields are left out; renamed fields use your label.
    """
    settings: dict[tuple[str, str], BuiltinField] = {
        (entity, field.name): field
        for entity in (Entity.APPLICATION, Entity.POSTING)
        for field in builtin_field_overview(entity)
    }
    columns: dict[str, Column] = {}
    for column in BUILTIN_COLUMNS:
        builtin = settings.get(column.builtin) if column.builtin else None
        if builtin is not None and builtin.is_hidden:
            continue
        if builtin is not None and builtin.is_renamed:
            # replace(): a copy of the (frozen, unchangeable) column with another label.
            column = replace(column, label=builtin.label)
        columns[column.key] = column
    for column in _custom_columns(Entity.APPLICATION, CUSTOM_PREFIX, ""):
        columns[column.key] = column
    for column in _custom_columns(Entity.POSTING, POSTING_CUSTOM_PREFIX, " (job)"):
        columns[column.key] = column
    return columns


def default_keys(available: dict[str, Column]) -> list[str]:
    """The standard columns, plus custom fields marked "show in table"."""
    keys = [key for key in DEFAULT_KEYS if key in available]
    keys += [
        key for key, column in available.items()
        if column.definition is not None and column.definition.show_in_table
    ]  # fmt: skip
    return keys


def resolve_columns(keys: Sequence[str], available: dict[str, Column]) -> list[Column]:
    """The columns to show for these keys (from the URL or a saved view).

    Unknown keys (a deleted custom field, a hidden built-in field, a hand-edited URL) are
    skipped, duplicates too; the locked title column is always there and comes first.
    No keys at all → the default columns.
    """
    chosen = list(dict.fromkeys(key for key in keys if key in available))  # keeps order
    if not chosen:
        chosen = default_keys(available)
    locked = [key for key, column in available.items() if column.locked]
    return [available[key] for key in dict.fromkeys([*locked, *chosen])]


def sort_expression(sort: str, available: Iterable[Column]) -> Any:
    """The expression for a sort key (without the leading "-"), or None if unknown."""
    for column in available:
        if column.key == sort:
            return column.sort
    return None

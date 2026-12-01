"""Filters for custom fields on the application list ("More filters").

Every active custom field marked "filterable" (of applications, and of job postings) gets
a filter. The kind of filter depends on the field type:

  choice: single choice, yes / no, multiple choice  → one value from a dropdown
  text:   text, long text, link, email              → "contains", ignoring case
  range:  number, money, rating, date               → from / to (both optional)

The form fields are named like the URL parameters: cf_<key> for an application's field,
pcf_<key> for a job posting's; a range adds _min / _max. The filtering itself happens in
the database (JSON key lookups), except for multiple choice, see apply().
"""

from dataclasses import dataclass
from typing import Any

from django import forms
from django.db.models import QuerySet

from organizer.core.forms import DateInput
from organizer.customfields.entities import Entity
from organizer.customfields.models import FieldDefinition
from organizer.customfields.types import FieldType, is_empty
from organizer.customfields.values import definitions_for

from .models import Application

CHOICE_TYPES = frozenset({FieldType.SINGLE_CHOICE, FieldType.BOOLEAN, FieldType.MULTI_CHOICE})
RANGE_TYPES = frozenset({FieldType.NUMBER, FieldType.MONEY, FieldType.RATING, FieldType.DATE})


@dataclass(frozen=True)
class CustomFilter:
    definition: FieldDefinition
    name: str  # the form field / URL parameter, e.g. "cf_vibe"
    path: str  # where the JSON lives: "custom_data" or "posting__custom_data"
    label: str

    @property
    def kind(self) -> str:
        if self.definition.field_type in CHOICE_TYPES:
            return "choice"
        if self.definition.field_type in RANGE_TYPES:
            return "range"
        return "text"

    @property
    def lookup(self) -> str:
        """The ORM path to the value, e.g. "custom_data__vibe"."""
        return f"{self.path}__{self.definition.key}"

    def form_fields(self) -> dict[str, forms.Field]:
        """The form field(s) of this filter, by name."""
        definition = self.definition
        if self.kind == "choice":
            if definition.field_type == FieldType.BOOLEAN:
                options = [("true", "Yes"), ("false", "No")]
            else:
                options = [(choice, choice) for choice in definition.choices]
            any_label = f"Any {self.label.lower()}"
            return {
                self.name: forms.ChoiceField(
                    label=self.label, choices=[("", any_label), *options], required=False
                )
            }
        if self.kind == "text":
            return {self.name: forms.CharField(label=self.label, required=False, max_length=100)}
        return {
            f"{self.name}_min": _range_field(definition, f"{self.label} from"),
            f"{self.name}_max": _range_field(definition, f"{self.label} to"),
        }

    def apply(
        self, applications: QuerySet[Application], data: dict[str, Any]
    ) -> QuerySet[Application]:
        """Narrow the applications with this filter's cleaned values (empty = no filter)."""
        if self.kind == "range":
            low, high = data.get(f"{self.name}_min"), data.get(f"{self.name}_max")
            # Dates are stored as ISO text ("2026-12-01"), which sorts like the date itself,
            # so comparing the texts works; numbers are compared as numbers.
            if low is not None:
                applications = applications.filter(**{f"{self.lookup}__gte": _json(low)})
            if high is not None:
                applications = applications.filter(**{f"{self.lookup}__lte": _json(high)})
            return applications
        value = data.get(self.name)
        if is_empty(value):
            return applications
        if self.kind == "text":
            return applications.filter(**{f"{self.lookup}__icontains": value})
        field_type = self.definition.field_type
        if field_type == FieldType.BOOLEAN:
            return applications.filter(**{self.lookup: value == "true"})
        if field_type == FieldType.SINGLE_CHOICE:
            return applications.filter(**{self.lookup: value})
        # Multiple choice: "the list contains this choice". A JSON "contains" lookup
        # doesn't exist on SQLite, so the matching rows are found in Python and then
        # filtered by id. Fine for one person's few hundred applications.
        matching = [
            pk
            for pk, stored in applications.values_list("pk", self.lookup)
            if isinstance(stored, list) and value in stored
        ]
        return applications.filter(pk__in=matching)


def _range_field(definition: FieldDefinition, label: str) -> forms.Field:
    if definition.field_type == FieldType.DATE:
        return forms.DateField(label=label, required=False, widget=DateInput())
    return forms.DecimalField(label=label, required=False)


def _json(value: Any) -> Any:
    """A cleaned form value as it is stored in the JSON (see customfields/types.py)."""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return float(value)


def custom_filters() -> list[CustomFilter]:
    """The filters for all active, filterable custom fields, in field order."""
    result = []
    for entity, prefix, path, suffix in (
        (Entity.APPLICATION, "cf_", "custom_data", ""),
        (Entity.POSTING, "pcf_", "posting__custom_data", " (job)"),
    ):
        for definition in definitions_for(entity).filter(is_filterable=True):
            result.append(
                CustomFilter(definition, prefix + definition.key, path, definition.label + suffix)
            )
    return result

"""Reading, writing and validating custom field VALUES.

The rest of the app should never touch record.custom_data directly: going through these
functions keeps the JSON in one consistent shape (see types.py: converted values, no
empty values stored).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django import forms
from django.db.models import QuerySet

from organizer.core.models import CustomDataModel

from .models import FieldDefinition
from .types import FieldType, is_empty


def definitions_for(entity: str, *, include_inactive: bool = False) -> QuerySet[FieldDefinition]:
    """The entity's field definitions in display order (only active ones by default)."""
    definitions = FieldDefinition.objects.filter(entity=entity)
    if not include_inactive:
        definitions = definitions.filter(is_active=True)
    return definitions


def form_field(definition: FieldDefinition, *, with_default: bool = False) -> forms.Field:
    """A Django form field that edits this custom field.

    with_default: pre-fill the default value (for "new record" forms only; an existing
    record shows what it has, even if that's empty).
    """
    kwargs: dict[str, Any] = {
        "label": definition.label,
        "help_text": definition.help_text,
        "required": definition.is_required,
    }
    if with_default and definition.default_value is not None:
        kwargs["initial"] = definition.spec.to_form(definition.default_value)
    return definition.spec.build(definition, kwargs)


def clean_value(definition: FieldDefinition, raw: Any) -> Any:
    """Validate raw input like a form would, and return it in its stored (JSON) form.

    Raises ValidationError for invalid input. Returns None for "no value".
    """
    cleaned = form_field(definition).clean(raw)
    return None if is_empty(cleaned) else definition.spec.to_json(cleaned)


def _from_json(definition: FieldDefinition, stored: Any, convert: str) -> Any:
    """Convert a stored value with the type's from_json / to_form.

    Values are validated before they are stored, but the database can still hold
    something unexpected (edited in the admin, or written by an older version of the
    app). Then the raw value is returned rather than crashing the page.
    """
    try:
        return getattr(definition.spec, convert)(stored)
    except (ValueError, TypeError, ArithmeticError):
        return stored


def read_values(record: CustomDataModel, definitions: Iterable[FieldDefinition]) -> dict[str, Any]:
    """{key: Python value} for the definitions this record has a value for."""
    data = record.custom_data or {}
    return {
        definition.key: _from_json(definition, data[definition.key], "from_json")
        for definition in definitions
        if definition.key in data
    }


def form_initial(record: CustomDataModel, definitions: Iterable[FieldDefinition]) -> dict[str, Any]:
    """{key: value as a form expects it}, to fill an edit form."""
    data = record.custom_data or {}
    return {
        definition.key: _from_json(definition, data[definition.key], "to_form")
        for definition in definitions
        if definition.key in data
    }


@dataclass(frozen=True)
class DisplayValue:
    """One custom value, ready for a detail page.

    text is the value as plain text; templates use field_type for the few types that
    need markup (links, dates in the user's format, multi-line text).
    """

    label: str
    field_type: str
    value: Any
    text: str


def display_text(definition: FieldDefinition, value: Any) -> str:
    """A stored value (already converted by read_values) as text for people."""
    field_type = definition.field_type
    if field_type == FieldType.BOOLEAN:
        return {True: "Yes", False: "No"}.get(value, str(value))
    if field_type == FieldType.MULTI_CHOICE and isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if not isinstance(value, Decimal):
        if field_type == FieldType.RATING:
            return f"{value}/5"
        return str(value)
    if field_type == FieldType.MONEY:
        return f"{value:,.2f}"  # 65000 → "65,000.00"
    # normalize() drops trailing zeros (12.5000 → 12.5); "f" avoids "1E+1" for 10.
    return f"{value.normalize():f}"


def display_values(record: CustomDataModel, entity: str) -> list[DisplayValue]:
    """The record's custom values that have a value, in field order (active fields only)."""
    definitions = list(definitions_for(entity))
    values = read_values(record, definitions)
    return [
        DisplayValue(
            label=definition.label,
            field_type=definition.field_type,
            value=values[definition.key],
            text=display_text(definition, values[definition.key]),
        )
        for definition in definitions
        if definition.key in values
    ]


def write_values(
    record: CustomDataModel,
    definitions: Iterable[FieldDefinition],
    cleaned: Mapping[str, Any],
) -> None:
    """Put cleaned form values ({key: Python value}) into record.custom_data.

    Only the given definitions are touched: values of inactive or deleted fields, and
    keys this code doesn't know (e.g. "demo" from the demo data), stay as they are.
    Does not save the record; the caller saves it together with its other changes.
    """
    data = dict(record.custom_data or {})  # a copy: don't change the dict in place
    for definition in definitions:
        if definition.key not in cleaned:
            continue
        value = cleaned[definition.key]
        if is_empty(value):
            data.pop(definition.key, None)
        else:
            data[definition.key] = definition.spec.to_json(value)
    record.custom_data = data

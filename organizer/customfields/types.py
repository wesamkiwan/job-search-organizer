"""The field types a custom field can have, and what each type means in code.

A registry, like the dashboard's metrics: one FieldTypeSpec per type says
  - which Django FORM field edits it (validation comes free with the form field),
  - how a cleaned Python value is stored in the JSON column (to_json) and read back
    (from_json): JSON only knows strings, numbers, true/false, null, lists and objects,
    so a date or a Decimal must be converted on the way in and out,
  - how a stored value is put back into a form (to_form).

Empty values are never stored: the key is left out of custom_data instead. So "does this
record have a value?" is simply "does custom_data have the key?" (custom_data__has_key).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django import forms
from django.db import models

from organizer.core.forms import DateInput

if TYPE_CHECKING:  # only for type hints; a real import would be circular
    from .models import FieldDefinition


class FieldType(models.TextChoices):
    TEXT = "text", "Text"
    LONG_TEXT = "long_text", "Long text"
    NUMBER = "number", "Number"
    MONEY = "money", "Money"
    DATE = "date", "Date"
    BOOLEAN = "boolean", "Yes / no"
    SINGLE_CHOICE = "single_choice", "Single choice"
    MULTI_CHOICE = "multi_choice", "Multiple choice"
    URL = "url", "Link (URL)"
    EMAIL = "email", "Email"
    RATING = "rating", "Rating (1-5)"


def is_empty(value: Any) -> bool:
    """None, "" and [] mean "no value". False and 0 are real values."""
    return value is None or value == "" or value == []


def _same(value: Any) -> Any:
    return value


# --- conversions -----------------------------------------------------------------------


def _decimal_to_json(value: Decimal) -> int | float:
    # Store numbers as JSON numbers (not strings) so the database can sort and sum them.
    # A whole number stays an int: 3 instead of 3.0.
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _json_to_decimal(value: Any) -> Decimal:
    # str() first: Decimal(0.1) would be 0.1000000000000000055511151231257827...
    return Decimal(str(value))


def _bool_to_form(value: Any) -> str:
    return {True: "true", False: "false"}.get(value, "")


# --- form fields -----------------------------------------------------------------------
# Each builder gets the definition and the common keyword arguments (label, help text,
# required, initial value) and returns a ready Django form field.

FormFieldBuilder = Callable[["FieldDefinition", dict[str, Any]], forms.Field]


def _text(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.CharField(max_length=255, **kwargs)


def _long_text(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.CharField(max_length=10_000, widget=forms.Textarea(attrs={"rows": 4}), **kwargs)


def _number(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.DecimalField(max_digits=15, decimal_places=4, **kwargs)


def _money(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.DecimalField(max_digits=12, decimal_places=2, min_value=0, **kwargs)


def _date(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.DateField(widget=DateInput(), **kwargs)


def _boolean(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    # Three answers, not a checkbox: an unticked checkbox can't tell "no" from "not
    # answered yet", and for the dashboard ("response rate with referral: yes / no")
    # that difference matters. TypedChoiceField turns the chosen text into a bool.
    return forms.TypedChoiceField(
        choices=[("", "Unknown"), ("true", "Yes"), ("false", "No")],
        coerce=lambda text: text == "true",
        empty_value=None,
        **kwargs,
    )


def _single_choice(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    choices = [("", "---------"), *((choice, choice) for choice in definition.choices)]
    return forms.ChoiceField(choices=choices, **kwargs)


def _multi_choice(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.MultipleChoiceField(
        choices=[(choice, choice) for choice in definition.choices],
        widget=forms.CheckboxSelectMultiple,
        **kwargs,
    )


def _url(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    # assume_scheme: "example.com" becomes "https://example.com" (as in HttpsURLField).
    return forms.URLField(assume_scheme="https", **kwargs)


def _email(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.EmailField(**kwargs)


def _rating(definition: "FieldDefinition", kwargs: dict[str, Any]) -> forms.Field:
    return forms.IntegerField(min_value=1, max_value=5, **kwargs)


@dataclass(frozen=True)
class FieldTypeSpec:
    build: FormFieldBuilder
    to_json: Callable[[Any], Any] = _same
    from_json: Callable[[Any], Any] = _same
    to_form: Callable[[Any], Any] = _same
    has_choices: bool = False  # needs a list of choices; a dashboard DIMENSION later
    is_number: bool = False  # can be summed or averaged; a dashboard MEASURE later


SPECS: dict[str, FieldTypeSpec] = {
    FieldType.TEXT: FieldTypeSpec(_text),
    FieldType.LONG_TEXT: FieldTypeSpec(_long_text),
    FieldType.NUMBER: FieldTypeSpec(
        _number, to_json=_decimal_to_json, from_json=_json_to_decimal, is_number=True
    ),
    FieldType.MONEY: FieldTypeSpec(
        _money, to_json=_decimal_to_json, from_json=_json_to_decimal, is_number=True
    ),
    FieldType.DATE: FieldTypeSpec(
        _date, to_json=date.isoformat, from_json=date.fromisoformat, to_form=date.fromisoformat
    ),
    FieldType.BOOLEAN: FieldTypeSpec(_boolean, to_form=_bool_to_form, has_choices=True),
    FieldType.SINGLE_CHOICE: FieldTypeSpec(_single_choice, has_choices=True),
    FieldType.MULTI_CHOICE: FieldTypeSpec(_multi_choice, has_choices=True),
    FieldType.URL: FieldTypeSpec(_url),
    FieldType.EMAIL: FieldTypeSpec(_email),
    FieldType.RATING: FieldTypeSpec(_rating, is_number=True),
}

# Types where the user types the list of choices (boolean has fixed ones).
TYPES_WITH_CHOICE_LIST = frozenset({FieldType.SINGLE_CHOICE, FieldType.MULTI_CHOICE})

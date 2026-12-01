"""Custom field definitions and settings for built-in fields. See ADR 0002.

A FieldDefinition only DESCRIBES a field. The values live in each record's custom_data
JSON column, keyed by the definition's key: {"referral": true, "team_size": 12}.
"""

import re
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils.text import slugify

from organizer.core.models import CustomDataModel, TimeStampedModel

from .entities import ENTITIES, Entity, builtin_fields, model_for
from .types import SPECS, TYPES_WITH_CHOICE_LIST, FieldType, FieldTypeSpec

KEY_MAX_LENGTH = 50
key_validator = RegexValidator(
    r"^[a-z][a-z0-9_]*$",
    "Use lowercase letters, digits and underscores, starting with a letter.",
)


class FieldDefinition(TimeStampedModel):
    """One custom field, e.g. "Referral (yes / no)" on applications."""

    entity = models.CharField(max_length=20, choices=Entity.choices)
    # blank=True: if you leave it empty, clean() makes one from the label.
    key = models.CharField(
        max_length=KEY_MAX_LENGTH,
        blank=True,
        validators=[key_validator],
        help_text="Name used to store the value. Made from the label if empty. "
        "Can't be changed later.",
    )
    label = models.CharField(max_length=100)
    help_text = models.CharField(max_length=255, blank=True)
    field_type = models.CharField(
        "type",
        max_length=20,
        choices=FieldType.choices,
        default=FieldType.TEXT,
        help_text="Can't be changed later.",
    )
    choices = models.JSONField(
        default=list, blank=True, help_text='For choice fields: a list such as ["A", "B"].'
    )
    is_required = models.BooleanField("required", default=False)
    default_value = models.JSONField(
        null=True, blank=True, help_text="Pre-filled when you create a new record."
    )
    order = models.PositiveSmallIntegerField(default=0, help_text="Smaller numbers come first.")
    show_in_table = models.BooleanField(default=False)
    is_filterable = models.BooleanField("filterable", default=False)
    is_active = models.BooleanField(
        "active", default=True, help_text="Inactive fields are hidden, but their data is kept."
    )

    class Meta:
        ordering = ("entity", "order", "id")
        constraints = (
            # The key identifies the value inside custom_data, so it must be unique per
            # entity. ("notes" on companies and "notes" on contacts don't collide.)
            models.UniqueConstraint(
                fields=("entity", "key"),
                name="unique_field_key_per_entity",
                violation_error_message="A field with this key already exists here.",
            ),
        )

    def __str__(self) -> str:
        return f"{self.get_entity_display()}: {self.label}"

    # --- validation --------------------------------------------------------------------

    def clean(self) -> None:
        """Rules that involve more than one field (Django calls this in full_clean)."""
        errors: dict[str, str] = {}
        self._check_unchangeable(errors)
        if not self.key and self.entity and self.label:
            self.key = self._key_from_label()
        elif self.key and self._key_taken():
            # Also enforced by the unique constraint, but a ModelForm skips constraints on
            # fields it doesn't edit (entity is set by the view), so check it here too.
            errors["key"] = "A field with this key already exists here."
        if self.label and self._label_taken():
            # Two fields called "Company vibe" on one form would be confusing. Checked
            # here only (no database constraint), so existing duplicates don't block a
            # migration; they can still be renamed or deleted.
            errors["label"] = "A field with this name already exists here."
        self.choices = self._clean_choices(errors)
        if not errors.get("choices") and self.default_value is not None:
            self._check_default(errors)
        if errors:
            raise ValidationError(errors)

    def _check_unchangeable(self, errors: dict[str, str]) -> None:
        """key and field_type are fixed once the field exists.

        Stored values are found by key, so renaming it would orphan them. And a changed
        type would make old values invalid ("Berlin" is not a number).
        """
        if self._state.adding:
            return
        old = FieldDefinition.objects.filter(pk=self.pk).values("key", "field_type").first()
        if old is None:
            return
        if self.key != old["key"]:
            errors["key"] = "The key can't be changed after the field was created."
        if self.field_type != old["field_type"]:
            errors["field_type"] = "The type can't be changed after the field was created."

    def _key_taken(self) -> bool:
        others = FieldDefinition.objects.filter(entity=self.entity, key=self.key)
        return others.exclude(pk=self.pk).exists()

    def _label_taken(self) -> bool:
        """Another field of this entity has the same label, ignoring upper/lower case
        (label__iexact) and surrounding spaces."""
        self.label = " ".join(self.label.split())
        others = FieldDefinition.objects.filter(entity=self.entity, label__iexact=self.label)
        return others.exclude(pk=self.pk).exists()

    def _key_from_label(self) -> str:
        """ "Team size (people)" → "team_size_people"; unique within the entity."""
        base = slugify(self.label).replace("-", "_")
        base = re.sub(r"[^a-z0-9_]", "", base)  # slugify keeps some characters we don't
        if not base or not base[0].isalpha():
            base = f"field_{base}".rstrip("_")
        base = base[: KEY_MAX_LENGTH - 4]  # room for a "_99" suffix
        taken = set(
            FieldDefinition.objects.filter(entity=self.entity).values_list("key", flat=True)
        )
        key, number = base, 2
        while key in taken:
            key, number = f"{base}_{number}", number + 1
        return key

    def _clean_choices(self, errors: dict[str, str]) -> list[str]:
        if self.field_type not in TYPES_WITH_CHOICE_LIST:
            return []  # other types have no choice list; drop anything left over
        if not isinstance(self.choices, list) or not all(
            isinstance(choice, str) for choice in self.choices
        ):
            errors["choices"] = "Choices must be a list of texts."
            return self.choices  # type: ignore[no-any-return]
        cleaned = [" ".join(choice.split()) for choice in self.choices]
        cleaned = [choice for choice in cleaned if choice]
        if not cleaned:
            errors["choices"] = "A choice field needs at least one choice."
        elif len(set(cleaned)) != len(cleaned):
            errors["choices"] = "Each choice may appear only once."
        else:
            self._check_removed_choices(cleaned, errors)
        return cleaned

    def _check_removed_choices(self, new: list[str], errors: dict[str, str]) -> None:
        """Removing (or renaming) a choice that records still use would make their values
        invalid, so it's blocked with the number of records affected."""
        if self._state.adding:
            return
        old = FieldDefinition.objects.filter(pk=self.pk).values_list("choices", flat=True).first()
        for choice in set(old or []) - set(new):
            used = self.count_choice_usage(choice)
            if used:
                errors["choices"] = (
                    f'"{choice}" is still used by {used} record{"s" if used != 1 else ""}. '
                    "Change those first."
                )
                return

    def _check_default(self, errors: dict[str, str]) -> None:
        # Validate the default exactly like a typed-in value (the same form field).
        from .values import clean_value

        try:
            self.default_value = clean_value(self, self.spec.to_form(self.default_value))
        except (ValidationError, ValueError, TypeError) as error:
            messages = error.messages if isinstance(error, ValidationError) else [str(error)]
            errors["default_value"] = " ".join(messages)

    # --- helpers -----------------------------------------------------------------------

    @property
    def spec(self) -> FieldTypeSpec:
        """The FieldTypeSpec of this field's type (types.py)."""
        return SPECS[self.field_type]

    @property
    def model(self) -> type[CustomDataModel]:
        return model_for(self.entity)

    def records_with_value(self) -> "models.QuerySet[Any]":
        """The records that have a value for this field (empty values aren't stored)."""
        return self.model.objects.filter(custom_data__has_key=self.key)  # type: ignore[attr-defined, no-any-return]

    def count_usage(self) -> int:
        return self.records_with_value().count()

    def count_choice_usage(self, choice: str) -> int:
        """How many records have this choice selected.

        Counted in Python: a JSON "list contains" lookup doesn't work on SQLite, and one
        person's job search has hundreds of records, not millions.
        """
        count = 0
        for data in self.records_with_value().values_list("custom_data", flat=True):
            value = data.get(self.key)
            if value == choice or (isinstance(value, list) and choice in value):
                count += 1
        return count


class SavedView(TimeStampedModel):
    """A named list setup: filters, columns and sort, e.g. "Open, high priority".

    A view is a snapshot of the list's URL state (filters, columns and sort all live in
    the URL), so opening it just means going to that URL. Stored as separate parts
    rather than one query string, so code can read and check them.
      filters: {"stage": ["3"], "cf_vibe": ["Startup"]} (URL parameter → its values)
      columns: ["title", "stage", "cf:referral"], empty = the default columns
      sort:    "-applied", empty = the default order
    Used for the application list for now (entity "application").
    """

    entity = models.CharField(max_length=20, choices=Entity.choices, default=Entity.APPLICATION)
    name = models.CharField(max_length=100)
    filters = models.JSONField(default=dict, blank=True)
    columns = models.JSONField(default=list, blank=True)
    sort = models.CharField(max_length=60, blank=True)
    is_default = models.BooleanField(
        "default", default=False, help_text="Opened when you go to the list."
    )

    class Meta:
        ordering = ("entity", Lower("name"))
        constraints = (
            models.UniqueConstraint(
                Lower("name"),
                "entity",
                name="unique_view_name_per_entity",
                violation_error_message="A view with this name already exists.",
            ),
            # At most one default view per entity (a partial unique constraint).
            models.UniqueConstraint(
                fields=("entity",),
                condition=models.Q(is_default=True),
                name="one_default_view_per_entity",
            ),
        )

    def __str__(self) -> str:
        return self.name


class BuiltinFieldSetting(TimeStampedModel):
    """Rename or hide a built-in field, e.g. call "Channel" "Applied via".

    Only fields with a setting get a row; everything else keeps the model's label and
    is shown. Built-in fields are real database columns, so they can't be deleted.
    """

    entity = models.CharField(max_length=20, choices=Entity.choices)
    field_name = models.CharField(max_length=50)
    label_override = models.CharField("label", max_length=100, blank=True)
    is_hidden = models.BooleanField("hidden", default=False)

    class Meta:
        ordering = ("entity", "field_name")
        constraints = (
            models.UniqueConstraint(
                fields=("entity", "field_name"),
                name="unique_builtin_setting_per_field",
                violation_error_message="This field already has a setting.",
            ),
        )

    def __str__(self) -> str:
        return f"{self.get_entity_display()}: {self.field_name}"

    def clean(self) -> None:
        if not self.entity:
            return  # clean_fields already reports the missing entity
        names = {field.name for field in builtin_fields(self.entity)}
        if self.field_name not in names:
            raise ValidationError({"field_name": "This entity has no such field."})
        if self.is_hidden and self.field_name in ENTITIES[self.entity].locked:
            raise ValidationError({"is_hidden": "This field is needed and can't be hidden."})

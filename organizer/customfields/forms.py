"""Forms for custom fields: the mixin that adds them to the app's forms."""

from typing import Any, ClassVar

from django import forms

from .services import builtin_field_overview
from .types import FieldType
from .values import definitions_for, form_field, form_initial, write_values

# Form field names of custom fields get this prefix, so a custom field with the key
# "notes" can't collide with the built-in "notes" field of the same form.
PREFIX = "cf_"

# Types whose input needs the whole width of the form.
WIDE_TYPES = frozenset({FieldType.LONG_TEXT, FieldType.MULTI_CHOICE})


class CustomFieldsFormMixin:
    """Adds an entity's custom fields to a ModelForm and applies the built-in field settings.

    Usage: class CompanyForm(CustomFieldsFormMixin, forms.ModelForm), with
    custom_entity = "company". The mixin must come BEFORE ModelForm, so that its
    __init__ and save() run first and then hand over to ModelForm's with super().

    What it does:
      - renames built-in fields and removes hidden ones (BuiltinFieldSetting),
      - appends one form field per active custom field ("cf_<key>"), filled with the
        record's values (or the defaults on a new record),
      - on save(), writes the cleaned custom values into instance.custom_data.
    """

    custom_entity: ClassVar[str]
    # Form fields that stand for a built-in model field under another name, e.g. the
    # posting form edits "company" through a "company_name" text box.
    builtin_aliases: ClassVar[dict[str, str]] = {}

    # Set in __init__ (declared here for mypy).
    fields: dict[str, forms.Field]
    instance: Any
    cleaned_data: dict[str, Any]
    wide_fields: tuple[str, ...]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._apply_builtin_settings()
        self.custom_definitions = list(definitions_for(self.custom_entity))
        self._add_custom_fields()

    def _apply_builtin_settings(self) -> None:
        for builtin in builtin_field_overview(self.custom_entity):
            name = self.builtin_aliases.get(builtin.name, builtin.name)
            if name not in self.fields:
                continue  # this form doesn't edit that field
            if builtin.is_hidden:
                # Not in the form = not changed on save: an existing value is kept, a new
                # record gets the model's default.
                del self.fields[name]
            elif builtin.is_renamed:
                self.fields[name].label = builtin.label

    def _add_custom_fields(self) -> None:
        is_new = not self.instance.pk
        initial = {} if is_new else form_initial(self.instance, self.custom_definitions)
        wide = list(getattr(self, "wide_fields", ()))
        for definition in self.custom_definitions:
            name = PREFIX + definition.key
            field = form_field(definition, with_default=is_new)
            if definition.key in initial:
                field.initial = initial[definition.key]
            self.fields[name] = field
            if definition.field_type in WIDE_TYPES:
                wide.append(name)
        # An instance attribute, so the class's wide_fields stays the same for every form.
        self.wide_fields = tuple(wide)

    def save(self, commit: bool = True) -> Any:
        instance = super().save(commit=False)  # type: ignore[misc]
        values = {
            definition.key: self.cleaned_data.get(PREFIX + definition.key)
            for definition in self.custom_definitions
        }
        write_values(instance, self.custom_definitions, values)
        if commit:
            instance.save()
            self.save_m2m()  # type: ignore[attr-defined]
        return instance

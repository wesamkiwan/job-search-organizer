"""Forms for custom fields: the mixin that adds them to the app's forms."""

from typing import Any, ClassVar

from django import forms

from .models import FieldDefinition
from .services import BuiltinField, builtin_field_overview
from .types import TYPES_WITH_CHOICE_LIST, FieldType, is_empty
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
    # The custom fields are inserted BEFORE this form field, so they sit among the short
    # fields instead of after the long text boxes (description, notes). None = at the end.
    custom_fields_before: ClassVar[str | None] = None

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
        custom: dict[str, forms.Field] = {}
        for definition in self.custom_definitions:
            name = PREFIX + definition.key
            field = form_field(definition, with_default=is_new)
            if definition.key in initial:
                field.initial = initial[definition.key]
            custom[name] = field
            if definition.field_type in WIDE_TYPES:
                wide.append(name)
        self.fields = self._insert_before(custom, self.custom_fields_before)
        # An instance attribute, so the class's wide_fields stays the same for every form.
        self.wide_fields = tuple(wide)

    def _insert_before(
        self, custom: dict[str, forms.Field], anchor: str | None
    ) -> dict[str, forms.Field]:
        """The form's fields with `custom` inserted before `anchor` (a new dict: Python
        dicts keep insertion order, and the template shows the fields in that order).
        If the anchor isn't in the form (e.g. you hid it), the custom fields go last."""
        if anchor not in self.fields:
            return {**self.fields, **custom}
        result: dict[str, forms.Field] = {}
        for name, field in self.fields.items():
            if name == anchor:
                result.update(custom)
            result[name] = field
        return result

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


# --- the settings page -----------------------------------------------------------------


class ChoiceListField(forms.CharField):
    """Edits a list of texts as a text box with one entry per line.

    to_python: the typed text → ["Startup", "Corporate"] (blank lines dropped).
    prepare_value: the stored list → the text shown in the box.
    """

    widget = forms.Textarea(attrs={"rows": 4})

    def to_python(self, value: Any) -> list[str]:  # type: ignore[override]
        text = super().to_python(value) or ""
        return [line.strip() for line in text.splitlines() if line.strip()]

    def prepare_value(self, value: Any) -> Any:
        return "\n".join(value) if isinstance(value, list) else value


class FieldDefinitionForm(forms.ModelForm):
    """Add or edit a custom field on the settings page.

    Adding: label, type, optional key, choices. Editing: key and type are fixed (shown
    as text by the page), and a "Default value" field appears that is built for the
    field's type (a date picker for dates, the choices for choice fields, ...), which is
    only possible once the type is known.
    """

    choices = ChoiceListField(
        required=False,
        help_text="One per line. Only for single and multiple choice fields.",
    )
    wide_fields: tuple[str, ...] = ("help_text", "choices")

    class Meta:
        model = FieldDefinition
        fields = (
            "label",
            "field_type",
            "key",
            "help_text",
            "choices",
            "is_required",
            "show_in_table",
            "is_filterable",
        )
        labels: ClassVar[dict[str, str]] = {
            "is_required": "Required",
            "show_in_table": "Show in the list",
            "is_filterable": "Filterable",
        }
        help_texts: ClassVar[dict[str, str]] = {
            "key": "Optional. Made from the label if empty; can't be changed later.",
            "help_text": "A hint shown below the field.",
            "show_in_table": "A column of the application list by default "
            "(applications and job postings).",
            "is_filterable": "A filter under “More filters” on the application list.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        definition: FieldDefinition = self.instance
        if definition.pk:
            del self.fields["key"]
            del self.fields["field_type"]
            if definition.field_type not in TYPES_WITH_CHOICE_LIST:
                del self.fields["choices"]
            default = form_field(definition)
            default.label = "Default value"
            default.required = False
            default.help_text = "Pre-filled when you add a new record."
            if definition.default_value is not None:
                default.initial = definition.spec.to_form(definition.default_value)
            # Named like the model field on purpose: when the model's clean() reports an
            # error for "default_value", the ModelForm shows it next to this field. (An
            # error for a field the form doesn't have would raise a ValueError.)
            self.fields["default_value"] = default
            if definition.field_type in WIDE_TYPES:
                self.wide_fields = (*self.wide_fields, "default_value")

    def clean(self) -> dict[str, Any]:
        super().clean()
        cleaned = self.cleaned_data
        if "default_value" in cleaned:
            # Hand the default to the model, whose clean() validates it once more
            # against the (possibly just changed) choices.
            value = cleaned["default_value"]
            definition: FieldDefinition = self.instance
            definition.default_value = None if is_empty(value) else definition.spec.to_json(value)
        return cleaned


class BuiltinSettingsForm(forms.Form):
    """All built-in fields of one entity in one form: a label box and a "hidden" box each.

    The form fields are made in __init__ from the entity's fields, named
    label__<field> and hidden__<field>. Locked fields get no "hidden" box.
    """

    def __init__(self, *args: Any, entity: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.entity = entity
        self.builtins: list[BuiltinField] = builtin_field_overview(entity)
        for builtin in self.builtins:
            self.fields[f"label__{builtin.name}"] = forms.CharField(
                label=builtin.default_label,
                required=False,
                max_length=100,
                initial=builtin.label if builtin.is_renamed else "",
                widget=forms.TextInput(attrs={"placeholder": builtin.default_label}),
            )
            if not builtin.is_locked:
                self.fields[f"hidden__{builtin.name}"] = forms.BooleanField(
                    label="Hidden", required=False, initial=builtin.is_hidden
                )

    def rows(self) -> list[tuple[BuiltinField, forms.BoundField, forms.BoundField | None]]:
        """(field, its label box, its hidden box or None) per field, for the template."""
        return [
            (
                builtin,
                self[f"label__{builtin.name}"],
                self[f"hidden__{builtin.name}"] if not builtin.is_locked else None,
            )
            for builtin in self.builtins
        ]

    def changes(self) -> dict[str, tuple[str, bool]]:
        """{field_name: (label, is_hidden)} from the cleaned data, for the service."""
        return {
            builtin.name: (
                self.cleaned_data.get(f"label__{builtin.name}", ""),
                bool(self.cleaned_data.get(f"hidden__{builtin.name}")),
            )
            for builtin in self.builtins
        }

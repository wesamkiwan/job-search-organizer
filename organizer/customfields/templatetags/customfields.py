"""Template tags for custom fields. Load them with {% load customfields %}.

A template tag library is a module in an app's templatetags/ package; the module name is
the name you {% load %}. register = template.Library() collects the tags and filters.
"""

from django import template

from organizer.core.models import CustomDataModel
from organizer.customfields.services import BuiltinField, builtin_field_overview
from organizer.customfields.values import DisplayValue, display_values

register = template.Library()


@register.simple_tag
def custom_values(record: CustomDataModel, entity: str) -> list[DisplayValue]:
    """{% custom_values company "company" as values %}: the record's custom values."""
    return display_values(record, entity)


@register.simple_tag
def builtin_fields(entity: str) -> dict[str, BuiltinField]:
    """{% builtin_fields "application" as af %}: the built-in fields with their settings.

    Then af.channel.is_hidden and af.channel.label work in the template.
    """
    return {field.name: field for field in builtin_field_overview(entity)}


@register.filter
def renamed(text: str, field: BuiltinField | None) -> str:
    """{{ "Applied"|renamed:af.applied_on }}: the page's own wording, unless you renamed
    the field in the settings; then your name wins."""
    if field is not None and field.is_renamed:
        return field.label
    return text

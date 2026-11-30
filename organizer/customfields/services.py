"""Write operations for custom fields, and the overview of built-in fields."""

from dataclasses import dataclass

from django.db import transaction

from .entities import ENTITIES, builtin_fields, default_label
from .models import BuiltinFieldSetting, FieldDefinition


@transaction.atomic
def delete_field_definition(definition: FieldDefinition) -> int:
    """Delete a field AND its stored values. Returns how many records lost a value.

    Deactivating (is_active=False) is the normal way to get rid of a field and keeps the
    data; this is the "really delete" path, which the UI only offers after showing the
    count and asking for confirmation. Without removing the values, a new field that
    reuses the key later would suddenly "have" old, unrelated data.

    atomic: either the values are removed AND the definition is deleted, or (on an
    error) nothing changes.
    """
    purged = 0
    for record in definition.records_with_value().select_for_update():
        record.custom_data.pop(definition.key, None)
        # save() per record (not one .update()): it sends post_save, so the dashboard
        # cache notices the change. Fine for a few hundred records.
        record.save(update_fields=["custom_data", "updated_at"])
        purged += 1
    definition.delete()
    return purged


@dataclass(frozen=True)
class BuiltinField:
    """One built-in field with its setting applied, for the settings page and forms."""

    name: str
    default_label: str
    label: str
    is_hidden: bool
    is_locked: bool  # can't be hidden

    @property
    def is_renamed(self) -> bool:
        return self.label != self.default_label


def builtin_field_overview(entity: str) -> list[BuiltinField]:
    """All configurable built-in fields of an entity, in model order."""
    settings = {
        setting.field_name: setting for setting in BuiltinFieldSetting.objects.filter(entity=entity)
    }
    locked = ENTITIES[entity].locked
    result = []
    for field in builtin_fields(entity):
        setting = settings.get(field.name)
        label = default_label(field)
        result.append(
            BuiltinField(
                name=field.name,
                default_label=label,
                label=(setting.label_override if setting and setting.label_override else label),
                is_hidden=bool(setting and setting.is_hidden),
                is_locked=field.name in locked,
            )
        )
    return result

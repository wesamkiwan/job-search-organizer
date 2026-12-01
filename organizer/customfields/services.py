"""Write operations for custom fields, and the overview of built-in fields."""

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Max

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


ORDER_STEP = 10  # gaps between order numbers leave room, like the pipeline stages


def next_order(entity: str) -> int:
    """The order number for a new field: after all existing ones."""
    last = FieldDefinition.objects.filter(entity=entity).aggregate(Max("order"))["order__max"]
    return (last or 0) + ORDER_STEP


@transaction.atomic
def move_field(definition: FieldDefinition, direction: str) -> None:
    """Move a field one place "up" (earlier) or "down" (later) among its entity's fields.

    Renumbers all of them 10, 20, 30, ... in their current order with the two swapped,
    which also repairs equal or messy order numbers (e.g. edited in the admin).
    """
    fields = list(FieldDefinition.objects.filter(entity=definition.entity))
    index = next(i for i, field in enumerate(fields) if field.pk == definition.pk)
    other = index - 1 if direction == "up" else index + 1
    if 0 <= other < len(fields):
        fields[index], fields[other] = fields[other], fields[index]
    for position, field in enumerate(fields, start=1):
        field.order = position * ORDER_STEP
    FieldDefinition.objects.bulk_update(fields, ["order"])


@transaction.atomic
def save_builtin_settings(entity: str, changes: dict[str, tuple[str, bool]]) -> None:
    """Store {field_name: (label, is_hidden)} for an entity's built-in fields.

    A field with no custom label and not hidden needs no row, so its row is deleted:
    only real changes are stored. An empty label (or the default one) means "no rename".
    """
    overview = {field.name: field for field in builtin_field_overview(entity)}
    for name, (label, is_hidden) in changes.items():
        builtin = overview[name]
        label = label.strip()
        if label == builtin.default_label:
            label = ""
        is_hidden = is_hidden and not builtin.is_locked
        if label or is_hidden:
            BuiltinFieldSetting.objects.update_or_create(
                entity=entity,
                field_name=name,
                defaults={"label_override": label, "is_hidden": is_hidden},
            )
        else:
            BuiltinFieldSetting.objects.filter(entity=entity, field_name=name).delete()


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


def hidden_builtin_fields(entity: str) -> set[str]:
    """The names of the entity's built-in fields you hid (one small query)."""
    hidden = BuiltinFieldSetting.objects.filter(entity=entity, is_hidden=True)
    return set(hidden.values_list("field_name", flat=True))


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

"""The kinds of records that can have custom fields ("entities"), and their built-in fields.

One central list, so that adding an entity later (e.g. interviews) is one entry here
instead of changes spread over the whole app.
"""

from dataclasses import dataclass
from typing import cast

from django.apps import apps
from django.db import models

from organizer.core.models import CustomDataModel


class Entity(models.TextChoices):
    APPLICATION = "application", "Application"
    POSTING = "posting", "Job posting"
    COMPANY = "company", "Company"
    CONTACT = "contact", "Contact"


@dataclass(frozen=True)
class EntityInfo:
    """What the app needs to know about one entity.

    model_label: "app_label.ModelName". We look the model up by name (apps.get_model)
                 instead of importing it, so this module can be imported from anywhere
                 without circular imports.
    locked:      built-in fields that can be renamed but NOT hidden, because the record
                 makes no sense without them (an application without a stage...).
    excluded:    model fields that are not shown as "fields" at all: filled in
                 automatically (slug, closed_at) or internal.
    """

    model_label: str
    locked: frozenset[str]
    excluded: frozenset[str] = frozenset()


# Fields no entity offers as configurable: the primary key, the custom data itself and
# the timestamps.
ALWAYS_EXCLUDED = frozenset({"id", "custom_data", "created_at", "updated_at"})

ENTITIES: dict[str, EntityInfo] = {
    Entity.APPLICATION: EntityInfo(
        "applications.Application",
        locked=frozenset({"posting", "stage"}),
        excluded=frozenset({"closed_at", "outcome_stage"}),
    ),
    Entity.POSTING: EntityInfo("jobs.JobPosting", locked=frozenset({"title", "source"})),
    Entity.COMPANY: EntityInfo(
        "companies.Company", locked=frozenset({"name"}), excluded=frozenset({"slug"})
    ),
    Entity.CONTACT: EntityInfo("companies.Contact", locked=frozenset({"first_name"})),
}


def model_for(entity: str) -> type[CustomDataModel]:
    """The model class of an entity, e.g. "company" → Company."""
    # cast: tells mypy "trust me, this is a CustomDataModel" (get_model only knows it's
    # SOME model). Every model in ENTITIES inherits CustomDataModel; a test checks it.
    return cast(type[CustomDataModel], apps.get_model(ENTITIES[entity].model_label))


def builtin_fields(entity: str) -> list[models.Field]:
    """The entity's built-in fields that can be renamed or hidden, in model order.

    _meta.get_fields() also returns REVERSE relations (e.g. company.contacts); they are
    not fields you fill in on this record, so they are skipped. editable=False fields never
    appear in forms, so they're skipped too.
    """
    info = ENTITIES[entity]
    skip = ALWAYS_EXCLUDED | info.excluded
    result = []
    for field in model_for(entity)._meta.get_fields():
        if not isinstance(field, models.Field):  # a reverse relation
            continue
        if field.name in skip or not field.editable:
            continue
        result.append(field)
    return result


def default_label(field: models.Field) -> str:
    """The label Django would show: the verbose_name, first letter capitalised."""
    name = str(field.verbose_name)
    return name[:1].upper() + name[1:]

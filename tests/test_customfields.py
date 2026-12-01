"""Custom fields backend (Phase 4, batch A): entities, field types, values, rules, services."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from organizer.applications.models import Application
from organizer.companies.models import Company, Contact
from organizer.core.models import CustomDataModel
from organizer.customfields import services
from organizer.customfields.admin import FieldDefinitionAdmin
from organizer.customfields.entities import (
    ENTITIES,
    Entity,
    builtin_fields,
    default_label,
    model_for,
)
from organizer.customfields.models import BuiltinFieldSetting, FieldDefinition
from organizer.customfields.types import FieldType, is_empty
from organizer.customfields.values import (
    clean_value,
    definitions_for,
    form_field,
    form_initial,
    read_values,
    write_values,
)
from organizer.jobs.models import JobPosting
from tests.factories import ApplicationFactory, CompanyFactory, FieldDefinitionFactory

pytestmark = pytest.mark.django_db


def choice_field(**kwargs: Any) -> FieldDefinition:
    defaults: dict[str, Any] = {
        "field_type": FieldType.SINGLE_CHOICE,
        "choices": ["Small", "Large"],
    }
    return FieldDefinitionFactory.create(**(defaults | kwargs))


# --- entities --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entity", "model"),
    [
        (Entity.APPLICATION, Application),
        (Entity.POSTING, JobPosting),
        (Entity.COMPANY, Company),
        (Entity.CONTACT, Contact),
    ],
)
def test_model_for_each_entity(entity: str, model: type) -> None:
    assert model_for(entity) is model


def test_every_entity_is_registered() -> None:
    assert set(ENTITIES) == set(Entity.values)
    for entity in ENTITIES:
        assert issubclass(model_for(entity), CustomDataModel)


def test_builtin_fields_skip_internal_and_automatic_fields() -> None:
    names = [field.name for field in builtin_fields(Entity.APPLICATION)]
    for internal in ("id", "custom_data", "created_at", "updated_at", "closed_at"):
        assert internal not in names
    assert "outcome_stage" not in names
    # Normal fields, a foreign key and the many-to-many tags are included, in model order.
    assert names[:2] == ["posting", "stage"]
    assert "tags" in names
    # Reverse relations (application.events) are not fields of the application.
    assert "events" not in names


def test_company_slug_is_not_configurable() -> None:
    names = [field.name for field in builtin_fields(Entity.COMPANY)]
    assert "slug" not in names
    assert "name" in names


def test_default_label_is_capitalised() -> None:
    field = Application._meta.get_field("follow_up_on")
    assert default_label(field) == "Follow up on"


# --- validating values (clean_value) ---------------------------------------------------


@pytest.mark.parametrize(
    ("field_type", "raw", "stored"),
    [
        (FieldType.TEXT, "  Berlin  ", "Berlin"),  # CharField strips spaces
        (FieldType.LONG_TEXT, "Line 1\nLine 2", "Line 1\nLine 2"),
        (FieldType.NUMBER, "12.50", 12.5),
        (FieldType.NUMBER, "3", 3),  # whole numbers stay ints
        (FieldType.NUMBER, "-2", -2),
        (FieldType.MONEY, "65000", 65000),
        (FieldType.DATE, "2026-12-01", "2026-12-01"),
        (FieldType.BOOLEAN, "true", True),
        (FieldType.BOOLEAN, "false", False),
        (FieldType.BOOLEAN, "", None),  # unknown
        (FieldType.URL, "example.com", "https://example.com"),
        (FieldType.EMAIL, "anna@example.com", "anna@example.com"),
        (FieldType.RATING, "4", 4),
        (FieldType.TEXT, "", None),
    ],
)
def test_clean_value_per_type(field_type: str, raw: Any, stored: Any) -> None:
    definition = FieldDefinitionFactory.build(field_type=field_type)
    assert clean_value(definition, raw) == stored


@pytest.mark.parametrize(
    ("field_type", "raw"),
    [
        (FieldType.NUMBER, "lots"),
        (FieldType.MONEY, "-1"),
        (FieldType.DATE, "31.02.2026"),
        (FieldType.EMAIL, "not-an-email"),
        (FieldType.URL, "not a url"),
        (FieldType.RATING, "6"),
        (FieldType.BOOLEAN, "maybe"),
    ],
)
def test_clean_value_rejects_invalid_input(field_type: str, raw: Any) -> None:
    definition = FieldDefinitionFactory.build(field_type=field_type)
    with pytest.raises(ValidationError):
        clean_value(definition, raw)


def test_clean_value_choices() -> None:
    single = choice_field()
    assert clean_value(single, "Small") == "Small"
    with pytest.raises(ValidationError):
        clean_value(single, "Medium")

    multi = choice_field(field_type=FieldType.MULTI_CHOICE)
    assert clean_value(multi, ["Small", "Large"]) == ["Small", "Large"]
    assert clean_value(multi, []) is None


def test_required_field_rejects_empty_value() -> None:
    definition = FieldDefinitionFactory.build(is_required=True)
    with pytest.raises(ValidationError, match="required"):
        clean_value(definition, "")


@pytest.mark.parametrize(
    ("value", "empty"), [(None, True), ("", True), ([], True), (False, False), (0, False)]
)
def test_is_empty(value: Any, empty: bool) -> None:
    assert is_empty(value) is empty


# --- form fields -----------------------------------------------------------------------


def test_form_field_uses_label_help_and_required() -> None:
    definition = FieldDefinitionFactory.build(
        label="Team size", help_text="People in the team", is_required=True
    )
    field = form_field(definition)
    assert field.label == "Team size"
    assert field.help_text == "People in the team"
    assert field.required is True


def test_form_field_default_only_for_new_records() -> None:
    definition = FieldDefinitionFactory.build(field_type=FieldType.BOOLEAN, default_value=True)
    assert form_field(definition, with_default=True).initial == "true"
    assert form_field(definition).initial is None


# --- reading and writing values --------------------------------------------------------


def test_read_values_converts_stored_json() -> None:
    number = FieldDefinitionFactory.create(key="team_size", field_type=FieldType.NUMBER)
    when = FieldDefinitionFactory.create(key="call_on", field_type=FieldType.DATE)
    missing = FieldDefinitionFactory.create(key="missing")
    record = ApplicationFactory.build(custom_data={"team_size": 12.5, "call_on": "2026-12-01"})

    values = read_values(record, [number, when, missing])

    assert values == {"team_size": Decimal("12.5"), "call_on": date(2026, 12, 1)}


def test_read_values_returns_raw_value_when_it_cannot_be_converted() -> None:
    when = FieldDefinitionFactory.create(key="call_on", field_type=FieldType.DATE)
    record = ApplicationFactory.build(custom_data={"call_on": "soon"})
    assert read_values(record, [when]) == {"call_on": "soon"}


def test_form_initial_uses_form_representation() -> None:
    flag = FieldDefinitionFactory.create(key="referral", field_type=FieldType.BOOLEAN)
    record = ApplicationFactory.build(custom_data={"referral": False})
    assert form_initial(record, [flag]) == {"referral": "false"}


def test_write_values_sets_removes_and_keeps_unknown_keys() -> None:
    size = FieldDefinitionFactory.create(key="team_size", field_type=FieldType.NUMBER)
    city = FieldDefinitionFactory.create(key="city")
    untouched = FieldDefinitionFactory.create(key="untouched")
    original = {"city": "Köln", "untouched": "keep", "demo": True}
    record = ApplicationFactory.build(custom_data=original)

    write_values(record, [size, city, untouched], {"team_size": Decimal("8"), "city": ""})

    # Set (converted to JSON), removed because empty, not in the form → kept, unknown → kept.
    assert record.custom_data == {"team_size": 8, "untouched": "keep", "demo": True}
    assert original == {"city": "Köln", "untouched": "keep", "demo": True}  # not changed


def test_definitions_for_orders_and_hides_inactive() -> None:
    second = FieldDefinitionFactory.create(order=20)
    first = FieldDefinitionFactory.create(order=10)
    inactive = FieldDefinitionFactory.create(order=5, is_active=False)
    FieldDefinitionFactory.create(entity=Entity.COMPANY)

    assert list(definitions_for(Entity.APPLICATION)) == [first, second]
    assert list(definitions_for(Entity.APPLICATION, include_inactive=True)) == [
        inactive,
        first,
        second,
    ]


# --- definition rules ------------------------------------------------------------------


def make(**kwargs: Any) -> FieldDefinition:
    """An unsaved definition, validated and saved the way a form would do it."""
    definition = FieldDefinition(**({"entity": Entity.APPLICATION} | kwargs))
    definition.full_clean()
    definition.save()
    return definition


@pytest.mark.parametrize(
    ("label", "key"),
    [
        ("Team size (people)", "team_size_people"),
        ("Gehalt über Tarif", "gehalt_uber_tarif"),
        ("123 go", "field_123_go"),
        ("!!!", "field"),
    ],
)
def test_key_is_made_from_label(label: str, key: str) -> None:
    assert make(label=label).key == key


def test_key_from_label_is_unique_per_entity() -> None:
    assert make(label="Referral").key == "referral"
    assert make(label="Referral?").key == "referral_2"  # another label, but the same key
    assert make(label="Referral", entity=Entity.COMPANY).key == "referral"


def test_label_must_be_unique_per_entity_ignoring_case() -> None:
    make(label="Company vibe")
    with pytest.raises(ValidationError) as error:
        make(label="  company   VIBE ")
    assert error.value.message_dict["label"] == ["A field with this name already exists here."]
    # Fine on another entity, and a field keeps its own label when it's edited.
    make(label="Company vibe", entity=Entity.COMPANY)
    own = FieldDefinition.objects.get(entity=Entity.APPLICATION)
    own.help_text = "changed"
    own.full_clean()


def test_key_must_be_lowercase_identifier() -> None:
    with pytest.raises(ValidationError) as error:
        make(label="X", key="Bad Key")
    assert "key" in error.value.message_dict


def test_duplicate_key_is_rejected() -> None:
    make(label="A", key="same")
    with pytest.raises(ValidationError, match="already exists"):
        make(label="B", key="same")


def test_key_and_type_cannot_change() -> None:
    definition = make(label="Team size", field_type=FieldType.NUMBER)
    definition.key = "other"
    definition.field_type = FieldType.TEXT
    with pytest.raises(ValidationError) as error:
        definition.full_clean()
    assert set(error.value.message_dict) == {"key", "field_type"}


def test_clean_copes_with_a_definition_deleted_meanwhile() -> None:
    definition = make(label="Size", field_type=FieldType.SINGLE_CHOICE, choices=["S"])
    FieldDefinition.objects.filter(pk=definition.pk).delete()  # e.g. in another tab
    definition.choices = ["M"]
    definition.clean()  # nothing to compare with, so no error


def test_label_and_other_settings_can_change() -> None:
    definition = make(label="Team size")
    definition.label = "Team (people)"
    definition.is_active = False
    definition.full_clean()  # no error


def test_choice_field_needs_choices() -> None:
    with pytest.raises(ValidationError, match="at least one choice"):
        make(label="Size", field_type=FieldType.SINGLE_CHOICE, choices=["  ", ""])


def test_choices_are_cleaned_and_must_be_unique() -> None:
    definition = make(label="Size", field_type=FieldType.SINGLE_CHOICE, choices=[" S ", "M  L"])
    assert definition.choices == ["S", "M L"]
    with pytest.raises(ValidationError, match="only once"):
        make(label="Size", field_type=FieldType.MULTI_CHOICE, choices=["S", "S "])


def test_choices_must_be_a_list_of_texts() -> None:
    with pytest.raises(ValidationError, match="list of texts"):
        make(label="Size", field_type=FieldType.SINGLE_CHOICE, choices={"a": 1})


def test_other_types_drop_choices() -> None:
    assert make(label="Notes", choices=["left", "over"]).choices == []


def test_removing_a_used_choice_is_blocked() -> None:
    single = make(label="Size", field_type=FieldType.SINGLE_CHOICE, choices=["S", "L"])
    multi = make(label="Langs", field_type=FieldType.MULTI_CHOICE, choices=["de", "en"])
    ApplicationFactory.create(custom_data={single.key: "S", multi.key: ["de", "en"]})
    ApplicationFactory.create(custom_data={multi.key: ["en"]})

    single.choices = ["L"]
    with pytest.raises(ValidationError, match='"S" is still used by 1 record\\.'):
        single.full_clean()

    multi.choices = ["de"]
    with pytest.raises(ValidationError, match='"en" is still used by 2 records'):
        multi.full_clean()

    multi.choices = ["en", "fr"]  # removing "de" (used once) is blocked too ...
    with pytest.raises(ValidationError, match='"de"'):
        multi.full_clean()
    single.choices = ["S"]  # ... but removing an unused choice is fine
    single.full_clean()


def test_default_value_is_validated_and_normalised() -> None:
    assert make(label="Size", field_type=FieldType.NUMBER, default_value="5").default_value == 5
    assert make(label="Referral", field_type=FieldType.BOOLEAN, default_value=True).default_value
    with pytest.raises(ValidationError) as error:
        make(label="Rating", field_type=FieldType.RATING, default_value=9)
    assert "default_value" in error.value.message_dict
    with pytest.raises(ValidationError) as error:
        make(label="When", field_type=FieldType.DATE, default_value="tomorrow")
    assert "default_value" in error.value.message_dict


def test_definition_str_and_usage_count() -> None:
    definition = make(label="Team size", entity=Entity.COMPANY)
    CompanyFactory.create(custom_data={definition.key: "5"})
    CompanyFactory.create()
    assert str(definition) == "Company: Team size"
    assert definition.count_usage() == 1


# --- deleting --------------------------------------------------------------------------


def test_delete_field_definition_removes_its_values() -> None:
    definition = FieldDefinitionFactory.create(key="referral")
    with_value = ApplicationFactory.create(custom_data={"referral": "yes", "other": 1})
    without = ApplicationFactory.create(custom_data={"other": 2})

    purged = services.delete_field_definition(definition)

    assert purged == 1
    assert not FieldDefinition.objects.filter(pk=definition.pk).exists()
    with_value.refresh_from_db()
    without.refresh_from_db()
    assert with_value.custom_data == {"other": 1}
    assert without.custom_data == {"other": 2}


# --- built-in field settings -----------------------------------------------------------


def test_builtin_overview_applies_settings() -> None:
    BuiltinFieldSetting.objects.create(
        entity=Entity.APPLICATION, field_name="channel", label_override="Applied via"
    )
    BuiltinFieldSetting.objects.create(
        entity=Entity.APPLICATION, field_name="notice_period", is_hidden=True
    )
    overview = {field.name: field for field in services.builtin_field_overview("application")}

    assert overview["channel"].label == "Applied via"
    assert overview["channel"].default_label == "Channel"
    assert overview["notice_period"].is_hidden
    assert overview["notes"].label == "Notes"
    assert not overview["notes"].is_hidden
    assert overview["stage"].is_locked
    assert not overview["notes"].is_locked


def test_builtin_setting_rules() -> None:
    unknown = BuiltinFieldSetting(entity=Entity.COMPANY, field_name="nope")
    with pytest.raises(ValidationError, match="no such field"):
        unknown.full_clean()

    locked = BuiltinFieldSetting(entity=Entity.COMPANY, field_name="name", is_hidden=True)
    with pytest.raises(ValidationError, match="can't be hidden"):
        locked.full_clean()

    renamed = BuiltinFieldSetting(entity=Entity.COMPANY, field_name="name", label_override="Firm")
    renamed.full_clean()
    renamed.save()
    assert str(renamed) == "Company: name"

    with pytest.raises(ValidationError, match="already has a setting"):
        BuiltinFieldSetting(entity=Entity.COMPANY, field_name="name").full_clean()


def test_builtin_setting_without_entity_reports_field_error() -> None:
    with pytest.raises(ValidationError) as error:
        BuiltinFieldSetting(field_name="name").full_clean()
    assert "entity" in error.value.message_dict


# --- admin -----------------------------------------------------------------------------


def test_admin_pages_load(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create()
    setting = BuiltinFieldSetting.objects.create(entity=Entity.COMPANY, field_name="industry")
    urls = [
        reverse("admin:customfields_fielddefinition_changelist"),
        reverse("admin:customfields_fielddefinition_add"),
        reverse("admin:customfields_fielddefinition_change", args=[definition.pk]),
        reverse("admin:customfields_builtinfieldsetting_changelist"),
        reverse("admin:customfields_savedview_changelist"),
        reverse("admin:customfields_builtinfieldsetting_change", args=[setting.pk]),
    ]
    for url in urls:
        assert admin_client.get(url).status_code == 200


def test_admin_fixes_key_and_type_after_creation() -> None:
    from django.contrib.admin.sites import site

    model_admin = FieldDefinitionAdmin(FieldDefinition, site)
    definition = FieldDefinitionFactory.create()
    assert "key" not in model_admin.get_readonly_fields(None)  # type: ignore[arg-type]
    assert {"key", "field_type"} <= set(
        model_admin.get_readonly_fields(None, definition)  # type: ignore[arg-type]
    )


def test_admin_delete_removes_values(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(key="referral")
    record = ApplicationFactory.create(custom_data={"referral": "yes"})
    url = reverse("admin:customfields_fielddefinition_delete", args=[definition.pk])

    response = admin_client.post(url, {"post": "yes"}, follow=True)

    assert "Removed values from 1 record(s)." in response.content.decode()
    record.refresh_from_db()
    assert record.custom_data == {}


def test_admin_bulk_delete_removes_values(admin_client: Client) -> None:
    first = FieldDefinitionFactory.create(key="a")
    second = FieldDefinitionFactory.create(key="b")
    record = ApplicationFactory.create(custom_data={"a": 1, "b": 2, "c": 3})
    url = reverse("admin:customfields_fielddefinition_changelist")

    admin_client.post(
        url,
        {"action": "delete_selected", "_selected_action": [first.pk, second.pk], "post": "yes"},
    )

    record.refresh_from_db()
    assert record.custom_data == {"c": 3}
    assert not FieldDefinition.objects.exists()

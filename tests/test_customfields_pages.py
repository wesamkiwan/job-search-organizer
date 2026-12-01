"""The "Fields" settings page (Phase 4, batch B)."""

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.customfields import services
from organizer.customfields.entities import Entity
from organizer.customfields.models import BuiltinFieldSetting, FieldDefinition
from organizer.customfields.types import FieldType
from tests.factories import CompanyFactory, FieldDefinitionFactory

pytestmark = pytest.mark.django_db

OVERVIEW = reverse("customfields:overview")


def overview(entity: str) -> str:
    return f"{OVERVIEW}?entity={entity}"


def create(client: Client, entity: str = Entity.COMPANY, **data: Any) -> Any:
    fields = {"label": "Team size", "field_type": FieldType.TEXT} | data
    return client.post(f"{reverse('customfields:create')}?entity={entity}", fields)


# --- overview --------------------------------------------------------------------------


def test_overview_defaults_to_applications(admin_client: Client) -> None:
    response = admin_client.get(OVERVIEW)
    assert response.context["entity"] == Entity.APPLICATION
    assertContains(response, "No fields of your own yet")
    assertContains(response, "Notice period")  # a built-in field of applications
    # An unknown entity in the URL falls back too instead of failing.
    assert admin_client.get(f"{OVERVIEW}?entity=nope").context["entity"] == Entity.APPLICATION


def test_overview_lists_fields_with_usage(admin_client: Client) -> None:
    used = FieldDefinitionFactory.create(entity=Entity.COMPANY, key="vibe", label="Vibe")
    FieldDefinitionFactory.create(entity=Entity.COMPANY, label="Old", is_active=False)
    FieldDefinitionFactory.create(entity=Entity.CONTACT, label="Not here")
    CompanyFactory.create_batch(2, custom_data={"vibe": "calm"})

    response = admin_client.get(overview(Entity.COMPANY))

    assertContains(response, "Vibe")
    assertContains(response, "2 records")
    assertContains(response, "Inactive")
    assertNotContains(response, "Not here")
    # The delete dialog says what will be lost.
    assertContains(response, f'id="delete-{used.pk}"')
    assertContains(response, "and these values")


def test_row_actions_are_buttons_and_delete_warns(admin_client: Client) -> None:
    first = FieldDefinitionFactory.create(order=1)
    FieldDefinitionFactory.create(order=2)

    html = admin_client.get(OVERVIEW).content.decode()

    # The first "up" and the last "down" are disabled; nothing gets disabled="False"
    # (which a browser would treat as disabled too).
    assert html.count("Already first") == 1
    assert html.count("Already last") == 1
    assert 'disabled="False"' not in html
    # Delete is a red button that opens a warning dialog with a red "Delete field" button.
    assert "border-danger/50" in html
    assert f"document.getElementById('delete-{first.pk}').showModal()" in html
    assert "bg-danger-soft text-danger" in html  # the warning icon of tone="danger"
    assert "bg-danger text-canvas" in html  # the solid confirm button


def test_sidebar_settings_is_highlighted_on_fields_page(admin_client: Client) -> None:
    html = admin_client.get(OVERVIEW).content.decode()
    assert '<a href="/settings/" aria-current="page"' in html


def test_settings_pages_have_tabs(admin_client: Client) -> None:
    for url in (reverse("core:settings"), OVERVIEW):
        response = admin_client.get(url)
        assertContains(response, f'href="{OVERVIEW}"')
        assertContains(response, 'aria-current="page"')


# --- add -------------------------------------------------------------------------------


def test_create_page_loads(admin_client: Client) -> None:
    response = admin_client.get(f"{reverse('customfields:create')}?entity={Entity.COMPANY}")
    assertContains(response, "A field on every company.")
    assert "default_value" not in response.context["form"].fields  # only once the type is known


def test_create_field(admin_client: Client) -> None:
    FieldDefinitionFactory.create(entity=Entity.COMPANY, order=40)

    response = create(admin_client, label="Team size (people)", field_type=FieldType.NUMBER)

    assertRedirects(response, overview(Entity.COMPANY))
    definition = FieldDefinition.objects.get(label="Team size (people)")
    assert definition.entity == Entity.COMPANY
    assert definition.key == "team_size_people"
    assert definition.order == 50  # after the existing field


def test_create_choice_field_from_lines(admin_client: Client) -> None:
    create(admin_client, label="Vibe", field_type=FieldType.SINGLE_CHOICE,
           choices="Startup\n\n  Corporate  \r\nAgency")  # fmt: skip
    assert FieldDefinition.objects.get().choices == ["Startup", "Corporate", "Agency"]


def test_create_shows_errors(admin_client: Client) -> None:
    FieldDefinitionFactory.create(entity=Entity.COMPANY, key="taken")

    response = create(admin_client, key="taken")
    assertContains(response, "A field with this key already exists here.")

    response = create(admin_client, field_type=FieldType.MULTI_CHOICE, choices="")
    assertContains(response, "A choice field needs at least one choice.")

    FieldDefinitionFactory.create(entity=Entity.COMPANY, label="Company vibe")
    response = create(admin_client, label="company vibe")
    assert response.context["form"].errors["label"] == [
        "A field with this name already exists here."
    ]

    assert FieldDefinition.objects.count() == 2


# --- edit ------------------------------------------------------------------------------


def edit_url(definition: FieldDefinition) -> str:
    return reverse("customfields:edit", args=[definition.pk])


def test_edit_page_fixes_key_and_type_and_offers_typed_default(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(field_type=FieldType.DATE, key="call_on")

    response = admin_client.get(edit_url(definition))

    form = response.context["form"]
    assert "key" not in form.fields
    assert "field_type" not in form.fields
    assert "choices" not in form.fields  # not a choice field
    assertContains(response, "call_on")
    assertContains(response, 'type="date"')  # the default is edited with a date picker


def test_edit_field_label_and_default(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(entity=Entity.COMPANY, field_type=FieldType.DATE)

    response = admin_client.post(
        edit_url(definition), {"label": "Founded", "default_value": "2001-05-04"}
    )

    assertRedirects(response, overview(Entity.COMPANY))
    definition.refresh_from_db()
    assert definition.label == "Founded"
    assert definition.default_value == "2001-05-04"


def test_edit_shows_existing_default_and_clears_it(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(field_type=FieldType.BOOLEAN, default_value=True)
    assert admin_client.get(edit_url(definition)).context["form"]["default_value"].value() == "true"

    admin_client.post(edit_url(definition), {"label": "Referral", "default_value": ""})

    definition.refresh_from_db()
    assert definition.default_value is None


def test_edit_choice_field_errors(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(
        entity=Entity.COMPANY,
        key="vibe",
        field_type=FieldType.SINGLE_CHOICE,
        choices=["Startup", "Corporate"],
        default_value="Corporate",
    )
    CompanyFactory.create(custom_data={"vibe": "Startup"})

    response = admin_client.post(
        edit_url(definition),
        {"label": "Vibe", "choices": "Corporate", "default_value": "Corporate"},
    )
    errors = response.context["form"].errors
    assert errors["choices"] == ['"Startup" is still used by 1 record. Change those first.']

    # Removing the choice that is the default: the default's error appears at its field.
    response = admin_client.post(
        edit_url(definition),
        {"label": "Vibe", "choices": "Startup", "default_value": "Corporate"},
    )
    assert "default_value" in response.context["form"].errors


def test_edit_wide_default_for_multi_choice(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(
        field_type=FieldType.MULTI_CHOICE, choices=["de", "en"]
    )
    form = admin_client.get(edit_url(definition)).context["form"]
    assert "default_value" in form.wide_fields


# --- actions ---------------------------------------------------------------------------


def test_toggle_deactivates_and_activates(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(label="Vibe")
    url = reverse("customfields:toggle", args=[definition.pk])

    response = admin_client.post(url, follow=True)
    assertContains(response, "“Vibe” deactivated; its data is kept.")
    definition.refresh_from_db()
    assert not definition.is_active

    admin_client.post(url)
    definition.refresh_from_db()
    assert definition.is_active


def test_actions_need_post(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create()
    for name, args in (("toggle", [definition.pk]), ("delete", [definition.pk]),
                       ("move", [definition.pk, "up"])):  # fmt: skip
        assert admin_client.get(reverse(f"customfields:{name}", args=args)).status_code == 405


def test_move_up_and_down(admin_client: Client) -> None:
    a = FieldDefinitionFactory.create(order=10)
    b = FieldDefinitionFactory.create(order=10)  # same number: the move repairs the order
    c = FieldDefinitionFactory.create(order=30)

    admin_client.post(reverse("customfields:move", args=[c.pk, "up"]))
    assert list(FieldDefinition.objects.all()) == [a, c, b]

    admin_client.post(reverse("customfields:move", args=[a.pk, "down"]))
    assert list(FieldDefinition.objects.all()) == [c, a, b]
    assert [f.order for f in FieldDefinition.objects.all()] == [10, 20, 30]

    # Moving the first one up changes nothing; an unknown direction is a 404.
    admin_client.post(reverse("customfields:move", args=[c.pk, "up"]))
    assert list(FieldDefinition.objects.all()) == [c, a, b]
    assert (
        admin_client.post(reverse("customfields:move", args=[c.pk, "sideways"])).status_code == 404
    )


def test_delete_removes_field_and_values(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(entity=Entity.COMPANY, key="vibe", label="Vibe")
    company = CompanyFactory.create(custom_data={"vibe": "calm"})

    response = admin_client.post(reverse("customfields:delete", args=[definition.pk]), follow=True)

    assertContains(response, "Field “Vibe” and its values in 1 record deleted.")
    assert not FieldDefinition.objects.exists()
    company.refresh_from_db()
    assert company.custom_data == {}


def test_delete_unused_field_message(admin_client: Client) -> None:
    definition = FieldDefinitionFactory.create(label="Vibe")
    response = admin_client.post(reverse("customfields:delete", args=[definition.pk]), follow=True)
    assertContains(response, "Field “Vibe” deleted.")


# --- built-in fields -------------------------------------------------------------------


def builtin_url(entity: str) -> str:
    return f"{reverse('customfields:builtin_save')}?entity={entity}"


def test_save_builtin_settings(admin_client: Client) -> None:
    BuiltinFieldSetting.objects.create(entity=Entity.COMPANY, field_name="size", is_hidden=True)

    response = admin_client.post(
        builtin_url(Entity.COMPANY),
        {
            "label__industry": "Sector",
            "hidden__headquarters": "on",
            "label__notes": "Notes",  # the default name: no rename
            "hidden__name": "on",  # locked: can't be hidden, the box doesn't even exist
            # size is not sent as hidden any more → its row is deleted
        },
        follow=True,
    )

    assertContains(response, "Built-in fields saved.")
    rows = {s.field_name: s for s in BuiltinFieldSetting.objects.filter(entity=Entity.COMPANY)}
    assert set(rows) == {"industry", "headquarters"}
    assert rows["industry"].label_override == "Sector"
    assert not rows["industry"].is_hidden
    assert rows["headquarters"].is_hidden
    assert rows["headquarters"].label_override == ""


def test_builtin_form_shows_current_settings(admin_client: Client) -> None:
    BuiltinFieldSetting.objects.create(
        entity=Entity.CONTACT, field_name="phone", label_override="Mobile", is_hidden=True
    )
    response = admin_client.get(overview(Entity.CONTACT))
    form = response.context["builtin_form"]
    assert form["label__phone"].value() == "Mobile"
    assert form["hidden__phone"].value() is True
    assert "hidden__first_name" not in form.fields  # locked
    assertContains(response, "Needed")


def test_builtin_save_with_too_long_name(admin_client: Client) -> None:
    response = admin_client.post(
        builtin_url(Entity.COMPANY), {"label__industry": "x" * 101}, follow=True
    )
    assertContains(response, "at most 100 characters")
    assert not BuiltinFieldSetting.objects.exists()


def test_save_builtin_settings_service_ignores_hidden_for_locked() -> None:
    services.save_builtin_settings(Entity.COMPANY, {"name": ("Firm", True)})
    setting = BuiltinFieldSetting.objects.get()
    assert setting.label_override == "Firm"
    assert not setting.is_hidden

"""Filters for custom fields on the application list ("More filters", Phase 4, batch C)."""

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from organizer.applications.forms import ApplicationFilterForm
from organizer.applications.selectors import application_list
from organizer.customfields.entities import Entity
from organizer.customfields.models import BuiltinFieldSetting
from organizer.customfields.types import FieldType
from tests.factories import ApplicationFactory, FieldDefinitionFactory

pytestmark = pytest.mark.django_db

LIST = reverse("applications:list")


def filterable(key: str, field_type: str, **kwargs: Any) -> None:
    FieldDefinitionFactory.create(
        key=key, label=key.title(), field_type=field_type, is_filterable=True, **kwargs
    )


def found(query: dict[str, Any]) -> list[str]:
    """The titles of the applications the list shows for this query string."""
    form = ApplicationFilterForm({"status": "all", **query})
    return sorted(a.posting.title for a in application_list(form.filters()))


def make(title: str, **custom: Any) -> None:
    ApplicationFactory.create(posting__title=title, custom_data=custom)


def test_single_choice_filter() -> None:
    filterable("vibe", FieldType.SINGLE_CHOICE, choices=["Startup", "Corporate"])
    make("a", vibe="Startup")
    make("b", vibe="Corporate")
    make("c")

    assert found({"cf_vibe": "Startup"}) == ["a"]
    assert found({"cf_vibe": ""}) == ["a", "b", "c"]  # "Any" = no filter
    assert found({"cf_vibe": "Nonsense"}) == ["a", "b", "c"]  # invalid → ignored


def test_boolean_filter() -> None:
    filterable("referral", FieldType.BOOLEAN)
    make("yes", referral=True)
    make("no", referral=False)
    make("unknown")

    assert found({"cf_referral": "true"}) == ["yes"]
    assert found({"cf_referral": "false"}) == ["no"]


def test_multi_choice_filter_means_contains() -> None:
    filterable("langs", FieldType.MULTI_CHOICE, choices=["de", "en"])
    make("both", langs=["de", "en"])
    make("english", langs=["en"])
    make("none")

    assert found({"cf_langs": "de"}) == ["both"]
    assert found({"cf_langs": "en"}) == ["both", "english"]


def test_text_filter_contains_ignoring_case() -> None:
    filterable("team", FieldType.TEXT)
    make("a", team="Platform Engineering")
    make("b", team="Data")
    assert found({"cf_team": "platform"}) == ["a"]


def test_number_range_filter() -> None:
    filterable("size", FieldType.NUMBER)
    for title, size in (("nine", 9), ("ten", 10), ("hundred", 100)):
        make(title, size=size)
    make("unknown")

    assert found({"cf_size_min": "10"}) == ["hundred", "ten"]  # numbers, not texts
    assert found({"cf_size_max": "10"}) == ["nine", "ten"]
    assert found({"cf_size_min": "10", "cf_size_max": "50"}) == ["ten"]
    assert found({"cf_size_min": "lots"}) == ["hundred", "nine", "ten", "unknown"]


def test_date_range_filter() -> None:
    filterable("call", FieldType.DATE)
    make("november", call="2026-11-15")
    make("december", call="2026-12-03")

    assert found({"cf_call_min": "2026-12-01"}) == ["december"]
    assert found({"cf_call_max": "2026-11-30"}) == ["november"]


def test_posting_custom_field_filter() -> None:
    FieldDefinitionFactory.create(
        key="team", label="Team", entity=Entity.POSTING, is_filterable=True
    )
    ApplicationFactory.create(posting__title="web", posting__custom_data={"team": "Web"})
    ApplicationFactory.create(posting__title="data", posting__custom_data={"team": "Data"})
    assert found({"pcf_team": "we"}) == ["web"]


def test_only_active_filterable_fields_get_filters() -> None:
    filterable("on", FieldType.TEXT)
    filterable("off", FieldType.TEXT, is_active=False)
    FieldDefinitionFactory.create(key="plain")  # not filterable
    names = [f.name for f in ApplicationFilterForm().custom_filters]
    assert names == ["cf_on"]


# --- the page --------------------------------------------------------------------------


def test_more_filters_panel(admin_client: Client) -> None:
    filterable("vibe", FieldType.SINGLE_CHOICE, choices=["Startup", "Corporate"])
    filterable("size", FieldType.NUMBER)
    make("Startup job", vibe="Startup")
    make("Corporate job", vibe="Corporate")

    response = admin_client.get(LIST)
    assertContains(response, "More filters")
    assertContains(response, "{ more: false }")  # closed when no custom filter is used
    assertContains(response, "Any vibe")
    assertContains(response, "Size from")

    response = admin_client.get(LIST, {"cf_vibe": "Startup"})
    assertContains(response, "{ more: true }")  # open, so you see why rows are missing
    assertContains(response, "Startup job")
    assertNotContains(response, "Corporate job")


def test_no_more_filters_button_without_filterable_fields(admin_client: Client) -> None:
    assertNotContains(admin_client.get(LIST), "More filters")


def test_filters_of_hidden_builtin_fields_disappear(admin_client: Client) -> None:
    for field_name, entity in (("priority", Entity.APPLICATION), ("city", Entity.POSTING)):
        BuiltinFieldSetting.objects.create(entity=entity, field_name=field_name, is_hidden=True)

    response = admin_client.get(LIST)

    form = response.context["form"]
    assert "priority" not in form.fields
    assert "city" not in form.fields
    assert "remote_type" in form.fields
    assertNotContains(response, 'name="priority"')

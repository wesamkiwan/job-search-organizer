"""Saved views of the application list (Phase 4, batch C)."""

from urllib.parse import parse_qs, urlparse

import pytest
from django.db import IntegrityError
from django.http import QueryDict
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.applications import saved_views
from organizer.customfields.models import SavedView
from organizer.customfields.types import FieldType
from tests.factories import ApplicationFactory, FieldDefinitionFactory, stage

pytestmark = pytest.mark.django_db

LIST = reverse("applications:list")


def query(text: str) -> QueryDict:
    return QueryDict(text)


def view(name: str = "Hot", **kwargs: object) -> SavedView:
    return SavedView.objects.create(name=name, **kwargs)


# --- snapshot / url --------------------------------------------------------------------


def test_snapshot_keeps_known_filters_columns_and_sort() -> None:
    FieldDefinitionFactory.create(key="vibe", field_type=FieldType.TEXT, is_filterable=True)
    state = saved_views.snapshot(
        query("q=dev&stage=&priority=high&cf_vibe=calm&page=3&view=1&junk=x"
              "&cols=stage&cols=company&sort=-applied")
    )  # fmt: skip
    # Empty values ("Any stage"), the page, the view and unknown parameters are dropped.
    assert state.filters == {"cf_vibe": ["calm"], "priority": ["high"], "q": ["dev"]}
    assert state.columns == ["stage", "company"]
    assert state.sort == "-applied"


def test_default_sort_counts_as_no_sort() -> None:
    assert saved_views.snapshot(query("sort=-updated")).sort == ""


def test_view_url_rebuilds_the_list_address() -> None:
    saved = view(filters={"priority": ["high"]}, columns=["stage"], sort="-applied")
    url = urlparse(saved_views.view_url(saved))
    assert url.path == LIST
    assert parse_qs(url.query) == {
        "priority": ["high"], "cols": ["stage"], "sort": ["-applied"], "view": [str(saved.pk)],
    }  # fmt: skip


def test_is_modified() -> None:
    saved = view(filters={"priority": ["high"]})
    assert not saved_views.is_modified(saved, query(f"priority=high&sort=-updated&view={saved.pk}"))
    assert saved_views.is_modified(saved, query("priority=low"))
    assert saved_views.is_modified(saved, query("priority=high&cols=stage"))


# --- model rules -----------------------------------------------------------------------


def test_view_names_are_unique_ignoring_case() -> None:
    view("Hot")
    with pytest.raises(IntegrityError):
        view("hot")


def test_set_default_keeps_only_one_default() -> None:
    first = view("First", is_default=True)
    second = view("Second")
    saved_views.set_default(second)
    first.refresh_from_db()
    assert not first.is_default
    assert str(second) == "Second"
    assert saved_views.default_view() == second
    saved_views.clear_default(second)
    assert saved_views.default_view() is None


# --- pages -----------------------------------------------------------------------------


def test_save_view(admin_client: Client) -> None:
    response = admin_client.post(
        reverse("applications:view_save"),
        {"name": "  High   priority ", "query": "priority=high&cols=stage&page=2"},
    )
    saved = SavedView.objects.get()
    assertRedirects(response, saved_views.view_url(saved), fetch_redirect_response=False)
    assert saved.name == "High priority"
    assert saved.filters == {"priority": ["high"]}
    assert saved.columns == ["stage"]
    assert not saved.is_default


def test_save_view_as_default(admin_client: Client) -> None:
    view("Old", is_default=True)
    admin_client.post(
        reverse("applications:view_save"),
        {"name": "New", "query": "", "make_default": "on"},
    )
    assert saved_views.default_view() == SavedView.objects.get(name="New")


def test_save_view_errors(admin_client: Client) -> None:
    view("Hot")
    response = admin_client.post(
        reverse("applications:view_save"), {"name": "HOT", "query": "priority=high"}, follow=True
    )
    assertContains(response, "A view with this name already exists.")
    response = admin_client.post(
        reverse("applications:view_save"), {"name": "", "query": "priority=high"}, follow=True
    )
    assertContains(response, "This field is required.")
    assert SavedView.objects.count() == 1
    # Back on the list with the filters you had.
    assert response.redirect_chain[-1][0] == f"{LIST}?priority=high"


def test_opening_a_view_shows_its_setup(admin_client: Client) -> None:
    ApplicationFactory.create(posting__title="Hot job", priority="high")
    ApplicationFactory.create(posting__title="Cold job", priority="low")
    saved = view("Hot", filters={"priority": ["high"]}, columns=["stage"])

    response = admin_client.get(saved_views.view_url(saved))

    assertContains(response, "Hot job")
    assertNotContains(response, "Cold job")
    assert response.context["active_view"] == saved
    assert not response.context["view_modified"]
    assertContains(response, f'<input type="hidden" name="view" value="{saved.pk}" form="filters">')
    assertContains(response, "Make default")
    assertContains(response, "Delete view…")
    assertNotContains(response, "Save changes")


def test_changed_view_offers_save_changes(admin_client: Client) -> None:
    ApplicationFactory.create()
    saved = view("Hot", filters={"priority": ["high"]})

    response = admin_client.get(LIST, {"priority": "low", "view": str(saved.pk)})

    assert response.context["view_modified"]
    assertContains(response, "Save changes")
    admin_client.post(
        reverse("applications:view_update", args=[saved.pk]), {"query": "priority=low"}
    )
    saved.refresh_from_db()
    assert saved.filters == {"priority": ["low"]}


def test_default_view_opens_on_the_bare_list_address(admin_client: Client) -> None:
    saved = view("Hot", filters={"priority": ["high"]}, is_default=True)

    assertRedirects(
        admin_client.get(LIST), saved_views.view_url(saved), fetch_redirect_response=False
    )
    # ?view=standard shows the plain list without redirecting; so do filtered addresses.
    assert admin_client.get(saved_views.standard_url()).status_code == 200
    assert admin_client.get(LIST, {"q": "dev"}).status_code == 200


def test_make_default_toggles(admin_client: Client) -> None:
    ApplicationFactory.create()  # without any application the page shows the first-run screen
    saved = view("Hot")
    url = reverse("applications:view_default", args=[saved.pk])

    response = admin_client.post(url, follow=True)
    assertContains(response, "now opens when you go to the list")
    saved.refresh_from_db()
    assert saved.is_default
    assertContains(response, "Remove as default")

    admin_client.post(url)
    saved.refresh_from_db()
    assert not saved.is_default


def test_delete_view(admin_client: Client) -> None:
    saved = view("Hot")
    response = admin_client.post(reverse("applications:view_delete", args=[saved.pk]))
    assertRedirects(response, saved_views.standard_url(), fetch_redirect_response=False)
    assert not SavedView.objects.exists()


def test_view_menu_lists_views(admin_client: Client) -> None:
    ApplicationFactory.create()
    view("Hot", is_default=True)
    view("Archive")
    response = admin_client.get(saved_views.standard_url())
    assertContains(response, "Standard list")
    assertContains(response, "Hot (default)")
    assertContains(response, "Archive")
    assertContains(response, "Save view…")


def test_unknown_view_id_is_ignored(admin_client: Client) -> None:
    ApplicationFactory.create(stage=stage("Applied"))
    response = admin_client.get(LIST, {"view": "999"})
    assert response.context["active_view"] is None
    response = admin_client.get(LIST, {"view": "abc"})
    assert response.context["active_view"] is None


def test_view_actions_need_post(admin_client: Client) -> None:
    saved = view("Hot")
    for name in ("view_update", "view_default", "view_delete"):
        assert admin_client.get(reverse(f"applications:{name}", args=[saved.pk])).status_code == 405
    assert admin_client.get(reverse("applications:view_save")).status_code == 405


def test_clear_filters_goes_to_the_standard_list(admin_client: Client) -> None:
    ApplicationFactory.create(priority="low")
    response = admin_client.get(LIST, {"priority": "high"})
    assertContains(response, f'href="{saved_views.standard_url()}"')

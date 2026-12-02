"""Custom fields in the app's forms and detail pages (Phase 4, batch B)."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.applications.forms import ApplicationForm
from organizer.applications.models import Application
from organizer.companies.forms import CompanyForm, ContactForm
from organizer.companies.models import Company
from organizer.customfields.entities import Entity
from organizer.customfields.models import BuiltinFieldSetting, FieldDefinition
from organizer.customfields.services import BuiltinField
from organizer.customfields.templatetags.customfields import renamed
from organizer.customfields.types import FieldType
from organizer.customfields.values import display_text
from organizer.jobs.forms import PostingForm
from tests.factories import (
    ApplicationFactory,
    CompanyFactory,
    ContactFactory,
    FieldDefinitionFactory,
    SourceFactory,
    stage,
)

pytestmark = pytest.mark.django_db


def field(key: str, entity: str = Entity.COMPANY, **kwargs: Any) -> FieldDefinition:
    return FieldDefinitionFactory.create(key=key, label=key.replace("_", " ").title(),
                                         entity=entity, **kwargs)  # fmt: skip


def setting(entity: str, name: str, **kwargs: Any) -> BuiltinFieldSetting:
    return BuiltinFieldSetting.objects.create(entity=entity, field_name=name, **kwargs)


# --- the form mixin --------------------------------------------------------------------


def test_form_gets_active_custom_fields_in_order() -> None:
    field("second", order=20)
    field("first", order=10, help_text="Shown below")
    field("gone", is_active=False)
    field("other_entity", entity=Entity.CONTACT)

    form = CompanyForm()

    custom = [name for name in form.fields if name.startswith("cf_")]
    assert custom == ["cf_first", "cf_second"]
    assert form.fields["cf_first"].label == "First"
    assert form.fields["cf_first"].help_text == "Shown below"


def test_new_record_gets_defaults_existing_record_its_values() -> None:
    field("referral", field_type=FieldType.BOOLEAN, default_value=True)
    company = CompanyFactory.create(custom_data={"referral": False})

    assert CompanyForm().fields["cf_referral"].initial == "true"
    assert CompanyForm(instance=company).fields["cf_referral"].initial == "false"
    # An existing record without a value shows it empty, not the default.
    assert CompanyForm(instance=CompanyFactory.create()).fields["cf_referral"].initial is None


def test_custom_fields_sit_before_the_long_text_fields() -> None:
    field("vibe")
    company_fields = list(CompanyForm().fields)
    assert company_fields.index("cf_vibe") == company_fields.index("description") - 1
    assert company_fields[-2:] == ["description", "notes"]

    field("met_at", entity=Entity.CONTACT)
    assert list(ContactForm().fields)[-2:] == ["cf_met_at", "notes"]


def test_custom_fields_go_last_when_the_anchor_is_hidden() -> None:
    field("vibe")
    setting(Entity.COMPANY, "description", is_hidden=True)
    assert list(CompanyForm().fields)[-1] == "cf_vibe"


def test_long_fields_span_the_whole_form() -> None:
    field("story", field_type=FieldType.LONG_TEXT)
    field("langs", field_type=FieldType.MULTI_CHOICE, choices=["de", "en"])
    field("short")

    form = CompanyForm()

    assert "cf_story" in form.wide_fields
    assert "cf_langs" in form.wide_fields
    assert "cf_short" not in form.wide_fields
    assert CompanyForm.wide_fields == ("name", "description", "notes")  # class unchanged


def test_hidden_builtin_field_is_removed_and_renamed_one_relabelled() -> None:
    setting(Entity.COMPANY, "industry", is_hidden=True)
    setting(Entity.COMPANY, "headquarters", label_override="Main office")

    form = CompanyForm()

    assert "industry" not in form.fields
    assert form.fields["headquarters"].label == "Main office"
    assert form.fields["size"].label == "Size"


def test_hidden_field_keeps_its_value_when_editing() -> None:
    company = CompanyFactory.create(name="Acme", industry="Energy")
    setting(Entity.COMPANY, "industry", is_hidden=True)

    form = CompanyForm({"name": "Acme AG"}, instance=company)
    assert form.is_valid(), form.errors
    form.save()

    company.refresh_from_db()
    assert company.name == "Acme AG"
    assert company.industry == "Energy"


def test_posting_form_with_hidden_company_and_currency() -> None:
    """The posting form sets initial values and links the company in its own code; with
    those fields hidden it must neither crash nor touch the company."""
    setting(Entity.POSTING, "company", is_hidden=True)
    setting(Entity.POSTING, "salary_currency", is_hidden=True)
    application = ApplicationFactory.create(posting__company=CompanyFactory.create(name="Acme"))
    posting = application.posting

    assert "company_name" not in PostingForm().fields
    form = PostingForm(
        {"title": "New title", "source": posting.source_id, "salary_period": "year"},
        instance=posting,
    )
    assert "company_name" not in form.fields
    assert form.is_valid(), form.errors
    form.save()

    posting.refresh_from_db()
    assert posting.title == "New title"
    assert posting.company is not None and posting.company.name == "Acme"


def test_application_form_with_hidden_currency() -> None:
    setting(Entity.APPLICATION, "salary_expectation_currency", is_hidden=True)
    form = ApplicationForm()
    assert "salary_expectation_currency" not in form.fields
    assert "stage" in form.fields


def test_contact_form_gets_custom_fields() -> None:
    field("met_at", entity=Entity.CONTACT)
    assert "cf_met_at" in ContactForm().fields


# --- saving through the pages ----------------------------------------------------------


def test_create_company_saves_custom_values(admin_client: Client) -> None:
    field("team_size", field_type=FieldType.NUMBER)
    field("langs", field_type=FieldType.MULTI_CHOICE, choices=["de", "en"])
    field("left_empty")

    response = admin_client.post(
        reverse("companies:create"),
        {"name": "Acme", "cf_team_size": "12.50", "cf_langs": ["de", "en"], "cf_left_empty": ""},
    )

    company = Company.objects.get()
    assertRedirects(response, company.get_absolute_url())
    # Converted to JSON values; the empty one isn't stored at all.
    assert company.custom_data == {"team_size": 12.5, "langs": ["de", "en"]}


def test_invalid_custom_value_shows_error_and_saves_nothing(admin_client: Client) -> None:
    field("team_size", field_type=FieldType.NUMBER)
    field("must", is_required=True)

    response = admin_client.post(
        reverse("companies:create"), {"name": "Acme", "cf_team_size": "lots"}
    )

    assert response.status_code == 200
    assertContains(response, "Enter a number.")
    assertContains(response, "This field is required.")
    assert not Company.objects.exists()


def test_edit_keeps_values_the_form_does_not_know(admin_client: Client) -> None:
    field("city_size")
    company = CompanyFactory.create(name="Acme", custom_data={"city_size": "big", "demo": True})

    admin_client.post(
        reverse("companies:edit", args=[company.slug]), {"name": "Acme", "cf_city_size": ""}
    )

    company.refresh_from_db()
    assert company.custom_data == {"demo": True}  # value cleared, unknown key kept


def test_create_application_saves_both_forms_custom_values(admin_client: Client) -> None:
    field("referral", entity=Entity.APPLICATION, field_type=FieldType.BOOLEAN)
    field("team", entity=Entity.POSTING)

    admin_client.post(
        reverse("applications:create"),
        {
            "posting-title": "Backend Developer",
            "posting-source": SourceFactory.create().pk,
            "posting-salary_currency": "EUR",
            "posting-salary_period": "year",
            "posting-cf_team": "Platform",
            "application-stage": stage("Applied").pk,
            "application-priority": "medium",
            "application-salary_expectation_currency": "EUR",
            "application-cf_referral": "true",
        },
    )

    application = Application.objects.get()
    assert application.custom_data == {"referral": True}
    assert application.posting.custom_data == {"team": "Platform"}


# --- detail pages ----------------------------------------------------------------------


def test_company_detail_shows_formatted_custom_values(admin_client: Client) -> None:
    field("referral", field_type=FieldType.BOOLEAN, order=1)
    field("budget", field_type=FieldType.MONEY, order=2)
    field("founded", field_type=FieldType.DATE, order=3)
    field("site", field_type=FieldType.URL, order=4)
    field("hr_mail", field_type=FieldType.EMAIL, order=5)
    field("langs", field_type=FieldType.MULTI_CHOICE, choices=["de", "en"], order=6)
    field("vibe", field_type=FieldType.RATING, order=7)
    field("hidden_one", is_active=False)
    company = CompanyFactory.create(
        custom_data={
            "referral": True,
            "budget": 65000,
            "founded": "2001-05-04",
            "site": "https://acme.example",
            "hr_mail": "hr@acme.example",
            "langs": ["de", "en"],
            "vibe": 4,
            "hidden_one": "secret",
        }
    )

    response = admin_client.get(company.get_absolute_url())

    for text in (
        "Referral",
        "Yes",
        "65,000.00 EUR",
        "04.05.2001",  # the default date format in Settings is German
        'href="https://acme.example"',
        'href="mailto:hr@acme.example"',
        "de, en",
        "4/5",
    ):
        assertContains(response, text)
    assertNotContains(response, "secret")
    assertNotContains(response, "No details yet.")


def test_application_detail_shows_both_entities_values(admin_client: Client) -> None:
    field("referral", entity=Entity.APPLICATION, field_type=FieldType.BOOLEAN)
    field("team", entity=Entity.POSTING)
    application = ApplicationFactory.create(custom_data={"referral": False})
    application.posting.custom_data = {"team": "Platform"}
    application.posting.save()

    response = admin_client.get(application.get_absolute_url())

    assertContains(response, '<dt class="text-ink-muted">Referral</dt>', html=False)
    assertContains(response, "Platform")


def test_detail_pages_apply_builtin_settings(admin_client: Client) -> None:
    setting(Entity.APPLICATION, "notice_period", is_hidden=True)
    setting(Entity.APPLICATION, "channel", label_override="Applied via")
    application = ApplicationFactory.create(notice_period="3 months", channel="email")
    setting(Entity.CONTACT, "phone", label_override="Mobile")
    setting(Entity.CONTACT, "notes", is_hidden=True)
    contact = ContactFactory.create(phone="0151 123", notes="Private note")

    response = admin_client.get(application.get_absolute_url())
    assertNotContains(response, "3 months")
    assertContains(response, "Applied via")

    response = admin_client.get(contact.get_absolute_url())
    assertContains(response, "Mobile")
    assertNotContains(response, "Private note")


def test_contact_detail_with_only_custom_values_is_not_empty(admin_client: Client) -> None:
    field("met_at", entity=Entity.CONTACT)
    contact = ContactFactory.create(email="", phone="", custom_data={"met_at": "Meetup"})

    response = admin_client.get(contact.get_absolute_url())

    assertContains(response, "Meetup")
    assertNotContains(response, "No details yet.")


# --- display helpers -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field_type", "value", "text"),
    [
        (FieldType.NUMBER, Decimal("12.5000"), "12.5"),
        (FieldType.NUMBER, Decimal("10"), "10"),  # not "1E+1"
        (FieldType.MONEY, Decimal("1234.5"), "1,234.50"),
        (FieldType.BOOLEAN, True, "Yes"),
        (FieldType.BOOLEAN, "odd", "odd"),  # an unexpected stored value is shown as it is
        (FieldType.RATING, 3, "3/5"),
        (FieldType.MULTI_CHOICE, ["a", "b"], "a, b"),
        (FieldType.TEXT, "plain", "plain"),
    ],
)
def test_display_text(field_type: str, value: Any, text: str) -> None:
    definition = FieldDefinitionFactory.build(field_type=field_type)
    assert display_text(definition, value) == text


def test_renamed_filter() -> None:
    plain = BuiltinField("channel", "Channel", "Channel", is_hidden=False, is_locked=False)
    custom = BuiltinField("channel", "Channel", "Applied via", is_hidden=False, is_locked=False)
    assert renamed("How", plain) == "How"  # the page's own wording
    assert renamed("How", custom) == "Applied via"
    assert renamed("How", None) == "How"

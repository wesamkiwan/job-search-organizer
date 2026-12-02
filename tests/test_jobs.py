from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from organizer.jobs.dedup import fingerprint
from organizer.jobs.models import JobPosting, Tag, TriageStatus
from tests.factories import CompanyFactory, JobPostingFactory, SourceFactory, TagFactory

pytestmark = pytest.mark.django_db


# --- Tag -------------------------------------------------------------------------------


def test_tag_defaults_and_str() -> None:
    tag = TagFactory.create(name="remote")
    assert tag.color == "neutral"
    assert str(tag) == "remote"


def test_tag_name_is_unique_ignoring_case() -> None:
    TagFactory.create(name="Python")
    with pytest.raises(IntegrityError):
        Tag.objects.create(name="python")


# --- JobPosting: defaults and relations ------------------------------------------------


def test_posting_defaults() -> None:
    posting = JobPostingFactory.create()
    assert posting.triage_status == TriageStatus.NEW
    assert posting.country == "DE"
    assert posting.salary_currency == "EUR"
    assert posting.found_at is not None
    assert posting.custom_data == {}


# Many-to-many works in both directions.
def test_posting_tags_both_directions() -> None:
    remote, python = TagFactory.create(name="remote"), TagFactory.create(name="python")
    posting = JobPostingFactory.create(tags=[remote, python])
    assert set(posting.tags.all()) == {remote, python}
    assert list(remote.postings.all()) == [posting]


# Deleting a company keeps its postings (SET_NULL); the name from the ad is still there.
def test_deleting_company_keeps_postings() -> None:
    posting = JobPostingFactory.create(company_name_raw="Acme GmbH")
    assert posting.company is not None
    posting.company.delete()
    posting.refresh_from_db()
    assert posting.company is None
    assert posting.company_display == "Acme GmbH"


def test_company_display_prefers_linked_company() -> None:
    posting = JobPostingFactory.create(company=CompanyFactory.create(name="Acme"))
    assert posting.company_display == "Acme"
    assert str(posting) == posting.title


# Newest first (ordering = "-found_at").
def test_postings_are_ordered_newest_first() -> None:
    older = JobPostingFactory.create(found_at="2026-01-01T10:00:00+01:00")
    newer = JobPostingFactory.create(found_at="2026-06-01T10:00:00+02:00")
    assert list(JobPosting.objects.all()) == [newer, older]


# --- JobPosting: validation ------------------------------------------------------------


# The database refuses min > max; equal values and open ranges are fine.
@pytest.mark.parametrize(
    ("salary_min", "salary_max", "is_valid"),
    [
        (50_000, 70_000, True),
        (60_000, 60_000, True),
        (None, 70_000, True),
        (50_000, None, True),
        (70_000, 50_000, False),
    ],
)
def test_salary_range_constraint(
    salary_min: int | None, salary_max: int | None, is_valid: bool
) -> None:
    posting = JobPostingFactory.build(
        source=SourceFactory.create(), company=None, salary_min=salary_min, salary_max=salary_max
    )
    if is_valid:
        posting.full_clean()
    else:
        with pytest.raises(ValidationError, match="minimum salary"):
            posting.full_clean()
        with pytest.raises(IntegrityError):
            posting.save()  # even without validation, the database says no


# clean(): "apply until" can't be before the posting date.
def test_valid_through_before_date_posted_is_invalid() -> None:
    posting = JobPostingFactory.build(
        source=SourceFactory.create(),
        company=None,
        date_posted=date(2026, 11, 20),
        valid_through=date(2026, 11, 1),
    )
    with pytest.raises(ValidationError) as error:
        posting.full_clean()
    assert "valid_through" in error.value.message_dict  # the error is on that field


# --- JobPosting: duplicate signals (filled in by save()) --------------------------------

LINKEDIN_URL = "https://www.linkedin.com/jobs/view/4012345678/?trk=public_jobs"


def test_save_fills_in_the_duplicate_signals() -> None:
    posting = JobPostingFactory.create(
        url=LINKEDIN_URL,
        title="Python Developer (m/w/d)",
        company=CompanyFactory.create(name="Acme GmbH"),
        city="Hamburg",
    )
    posting.refresh_from_db()  # what is really in the database
    assert posting.canonical_url == "https://linkedin.com/jobs/view/4012345678"
    assert posting.external_id == "linkedin:4012345678"
    assert posting.fingerprint == fingerprint("Acme", "Python Developer", "Hamburg")
    assert posting.description_html == ""
    assert posting.raw_data == {}


# Without a linked company, the name from the ad is used for the fingerprint.
def test_fingerprint_uses_company_name_from_the_ad() -> None:
    posting = JobPostingFactory.create(company=None, company_name_raw="Acme", title="Dev", city="")
    assert posting.fingerprint == fingerprint("Acme", "Dev", "")


def test_remote_posting_without_city_gets_remote_fingerprint() -> None:
    posting = JobPostingFactory.create(
        company=None, company_name_raw="Acme", title="Dev", city="", remote_type="remote"
    )
    assert posting.fingerprint == fingerprint("Acme", "Dev", "", remote=True)


def test_changing_the_link_updates_the_signals() -> None:
    posting = JobPostingFactory.create(url=LINKEDIN_URL)
    posting.url = "https://acme.de/careers/42?utm_source=newsletter"
    posting.save()
    posting.refresh_from_db()
    assert posting.canonical_url == "https://acme.de/careers/42"
    assert posting.external_id == ""  # the LinkedIn id no longer applies


# An id that did not come from a link (e.g. an API adapter later) survives a link change.
def test_external_id_from_elsewhere_is_kept() -> None:
    posting = JobPostingFactory.create(url="")
    JobPosting.objects.filter(pk=posting.pk).update(external_id="ba-123")
    posting.refresh_from_db()
    posting.url = "https://acme.de/careers/42"
    posting.save()
    posting.refresh_from_db()
    assert posting.external_id == "ba-123"


# save(update_fields=[...]): the signals are written when an input is among the fields...
def test_update_fields_with_an_input_also_writes_the_signals() -> None:
    posting = JobPostingFactory.create(url="")
    posting.url = LINKEDIN_URL
    posting.save(update_fields=["url"])
    posting.refresh_from_db()
    assert posting.external_id == "linkedin:4012345678"


# ... and not recomputed at all when only other fields are saved.
def test_update_fields_without_inputs_leaves_the_signals_alone() -> None:
    posting = JobPostingFactory.create(url=LINKEDIN_URL)
    JobPosting.objects.filter(pk=posting.pk).update(fingerprint="old")
    posting.refresh_from_db()
    posting.triage_status = TriageStatus.SAVED
    posting.save(update_fields=["triage_status", "updated_at"])
    posting.refresh_from_db()
    assert posting.fingerprint == "old"
    assert posting.triage_status == TriageStatus.SAVED


# --- Admin -----------------------------------------------------------------------------


def test_posting_admin_search_by_company(admin_client: Client) -> None:
    JobPostingFactory.create(title="Backend Engineer", company=CompanyFactory.create(name="Acme"))
    JobPostingFactory.create(title="Data Analyst")
    url = reverse("admin:jobs_jobposting_changelist")
    response = admin_client.get(url, {"q": "acme"})  # searches company__name too
    assertContains(response, "Backend Engineer")
    assertNotContains(response, "Data Analyst")


def test_posting_admin_filter_by_status(admin_client: Client) -> None:
    JobPostingFactory.create(title="Saved one", triage_status=TriageStatus.SAVED)
    JobPostingFactory.create(title="New one")
    url = reverse("admin:jobs_jobposting_changelist")
    response = admin_client.get(url, {"triage_status__exact": "saved"})
    assertContains(response, "Saved one")
    assertNotContains(response, "New one")


def test_posting_admin_pages_load(admin_client: Client) -> None:
    posting = JobPostingFactory.create(tags=[TagFactory.create()])
    assert admin_client.get(reverse("admin:jobs_jobposting_add")).status_code == 200
    change_url = reverse("admin:jobs_jobposting_change", args=[posting.pk])
    assert admin_client.get(change_url).status_code == 200


def test_tag_admin_shows_posting_count(admin_client: Client) -> None:
    tag = TagFactory.create(name="remote")
    JobPostingFactory.create_batch(2, tags=[tag])
    response = admin_client.get(reverse("admin:jobs_tag_changelist"))
    assert response.context["cl"].result_list[0]._posting_count == 2

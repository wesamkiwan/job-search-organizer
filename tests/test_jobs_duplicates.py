"""Spotting the same job ad twice: the unique job id per source, the form check,
find_duplicates, the admin box and the data migration that fills in old postings."""

import importlib
from io import StringIO

import pytest
from django.apps import apps
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains

from organizer.applications.models import Application
from organizer.jobs.dedup import fingerprint
from organizer.jobs.models import JobPosting
from organizer.jobs.selectors import find_duplicates
from tests.factories import CompanyFactory, JobPostingFactory, SourceFactory
from tests.test_applications_pages import CREATE_URL, create_data

pytestmark = pytest.mark.django_db

LINKEDIN_URL = "https://www.linkedin.com/jobs/view/4012345678/"


# --- Unique job id per source ------------------------------------------------------------


def test_database_refuses_the_same_job_id_from_the_same_source() -> None:
    source = SourceFactory.create(name="LinkedIn")
    JobPostingFactory.create(source=source, url=LINKEDIN_URL)
    with pytest.raises(IntegrityError):
        JobPostingFactory.create(source=source, url=LINKEDIN_URL + "?trk=x")


# The constraint is partial: postings without an id are never compared.
def test_many_postings_without_job_id_are_fine() -> None:
    source = SourceFactory.create(name="Manual")
    JobPostingFactory.create_batch(3, source=source, url="")
    assert JobPosting.objects.filter(external_id="").count() == 3


def test_same_job_id_from_another_source_is_allowed() -> None:
    JobPostingFactory.create(source=SourceFactory.create(name="LinkedIn"), url=LINKEDIN_URL)
    JobPostingFactory.create(source=SourceFactory.create(name="Manual"), url=LINKEDIN_URL)
    assert JobPosting.objects.filter(external_id="linkedin:4012345678").count() == 2


# clean() finds it first, so forms can show a message instead of an error page.
def test_clean_reports_the_same_job_id() -> None:
    source = SourceFactory.create(name="LinkedIn")
    JobPostingFactory.create(source=source, url=LINKEDIN_URL, title="Python Developer")
    posting = JobPostingFactory.build(source=source, company=None, url=LINKEDIN_URL)
    with pytest.raises(ValidationError) as error:
        posting.full_clean()
    assert "Python Developer" in error.value.message_dict[NON_FIELD_ERRORS][0]


def test_clean_lets_a_posting_keep_its_own_job_id() -> None:
    posting = JobPostingFactory.create(url=LINKEDIN_URL)
    posting.full_clean()  # no error: the only posting with that id is itself


def test_create_page_shows_the_same_job_id_as_form_error(admin_client: Client) -> None:
    data = create_data(**{"posting-url": LINKEDIN_URL})
    admin_client.post(CREATE_URL, data)  # the first time it is saved
    response = admin_client.post(CREATE_URL, create_data(**{"posting-url": LINKEDIN_URL}))
    assert response.status_code == 200  # the form again, not an error page
    assertContains(response, "This job is already saved: “Backend Developer”")
    assert Application.objects.count() == 1


# --- find_duplicates ---------------------------------------------------------------------


def test_finds_same_link_written_differently() -> None:
    first = JobPostingFactory.create(url="https://acme.de/jobs/7?utm_source=mail")
    second = JobPostingFactory.create(url="https://www.acme.de/jobs/7/")
    assert list(find_duplicates(second)) == [first]


def test_finds_same_job_on_another_site_by_fingerprint() -> None:
    acme = CompanyFactory.create(name="Acme GmbH")
    stepstone = JobPostingFactory.create(
        company=acme, title="Python Developer (m/w/d)", city="Hamburg", url=""
    )
    linkedin = JobPostingFactory.create(
        company=None, company_name_raw="ACME AG", title="Python Developer", city="Hamburg"
    )
    assert list(find_duplicates(linkedin)) == [stepstone]
    assert list(find_duplicates(stepstone)) == [linkedin]


def test_finds_same_job_id_from_the_same_source() -> None:
    source = SourceFactory.create(name="Arbeitsagentur")
    first = JobPostingFactory.create(source=source, url="", title="A")
    second = JobPostingFactory.create(source=source, url="", title="B")
    # Ids from an API adapter (Phase 6) are set directly, not read from a link.
    JobPosting.objects.filter(pk=first.pk).update(external_id="ba-1", fingerprint="")
    second.external_id, second.fingerprint = "ba-1", ""
    assert list(find_duplicates(second)) == [first]


def test_unrelated_postings_are_not_duplicates() -> None:
    JobPostingFactory.create(title="Data Analyst", city="Berlin", url="https://a.de/1")
    posting = JobPostingFactory.create(title="Python Dev", city="Hamburg", url="https://a.de/2")
    assert not find_duplicates(posting).exists()


def test_posting_without_any_signal_has_no_duplicates() -> None:
    JobPostingFactory.create(company=None, company_name_raw="", url="")
    posting = JobPostingFactory.create(company=None, company_name_raw="", url="")
    assert (posting.canonical_url, posting.external_id, posting.fingerprint) == ("", "", "")
    assert not find_duplicates(posting).exists()


# An unsaved posting (e.g. an import preview) is compared after refresh_identity().
def test_unsaved_posting_after_refresh_identity() -> None:
    saved = JobPostingFactory.create(url=LINKEDIN_URL)
    preview = JobPostingFactory.build(source=saved.source, company=None, url=LINKEDIN_URL)
    preview.refresh_identity()
    assert list(find_duplicates(preview)) == [saved]


# --- Admin -------------------------------------------------------------------------------


def test_admin_lists_possible_duplicates(admin_client: Client) -> None:
    first = JobPostingFactory.create(title="Backend <Dev>", url="https://acme.de/jobs/7")
    second = JobPostingFactory.create(url="https://acme.de/jobs/7?ref=x")
    response = admin_client.get(reverse("admin:jobs_jobposting_change", args=[second.pk]))
    assertContains(response, f'<a href="{first.get_absolute_url()}">Backend &lt;Dev&gt;</a>')


def test_admin_says_none_without_duplicates(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    response = admin_client.get(reverse("admin:jobs_jobposting_change", args=[posting.pk]))
    assertContains(response, '<div class="readonly">None</div>', html=True)
    # On the add page the posting has no id yet: nothing to compare.
    assert admin_client.get(reverse("admin:jobs_jobposting_add")).status_code == 200


# --- Data migration 0003 -----------------------------------------------------------------

# The module name starts with a digit, so it can't be imported with a normal import line.
fill_in_migration = importlib.import_module(
    "organizer.jobs.migrations.0003_fill_in_posting_identity"
)


def wipe_signals() -> None:
    """Make the postings look like they did before the fields existed."""
    JobPosting.objects.update(canonical_url="", external_id="", fingerprint="")


def test_migration_fills_in_old_postings() -> None:
    posting = JobPostingFactory.create(
        url=LINKEDIN_URL, company=CompanyFactory.create(name="Acme"), title="Dev", city="Köln"
    )
    remote = JobPostingFactory.create(
        company=None, company_name_raw="Globex", title="Dev", city="", remote_type="remote"
    )
    wipe_signals()
    # The real app registry stands in for the historical one: same fields.
    fill_in_migration.fill_in(apps, None)
    posting.refresh_from_db()
    remote.refresh_from_db()
    assert posting.canonical_url == "https://linkedin.com/jobs/view/4012345678"
    assert posting.external_id == "linkedin:4012345678"
    assert posting.fingerprint == fingerprint("Acme", "Dev", "Köln")
    assert remote.fingerprint == fingerprint("Globex", "Dev", "", remote=True)


# Two old postings with the same job id and source: only the oldest keeps the id, so the
# unique constraint (migration 0004) can be added afterwards.
def test_migration_gives_a_job_id_only_once_per_source() -> None:
    source = SourceFactory.create(name="LinkedIn")
    older = JobPostingFactory.create(source=source, url="", found_at="2026-01-01T10:00:00Z")
    newer = JobPostingFactory.create(source=source, url="", found_at="2026-02-01T10:00:00Z")
    JobPosting.objects.update(url=LINKEDIN_URL)  # update() skips save(): no constraint check yet
    wipe_signals()
    fill_in_migration.fill_in(apps, None)
    older.refresh_from_db()
    newer.refresh_from_db()
    assert older.external_id == "linkedin:4012345678"
    assert newer.external_id == ""
    assert newer.canonical_url == older.canonical_url  # still found as a duplicate


# --- manage.py refresh_posting_identity --------------------------------------------------


def run_refresh() -> str:
    out = StringIO()  # catches what the command prints
    call_command("refresh_posting_identity", stdout=out)
    return out.getvalue()


def test_refresh_command_recomputes_changed_signals() -> None:
    posting = JobPostingFactory.create(url=LINKEDIN_URL)
    JobPostingFactory.create()  # already up to date: not counted
    JobPosting.objects.filter(pk=posting.pk).update(canonical_url="", fingerprint="old")
    output = run_refresh()
    posting.refresh_from_db()
    assert posting.canonical_url == "https://linkedin.com/jobs/view/4012345678"
    assert posting.fingerprint != "old"
    assert "Updated 1 posting(s)." in output
    assert "left without a job id" not in output


def test_refresh_command_gives_a_job_id_only_once_per_source() -> None:
    source = SourceFactory.create(name="LinkedIn")
    older = JobPostingFactory.create(source=source, url="", found_at="2026-01-01T10:00:00Z")
    newer = JobPostingFactory.create(source=source, url="", found_at="2026-02-01T10:00:00Z")
    JobPosting.objects.update(url=LINKEDIN_URL)  # as if the rules had just learned this link
    output = run_refresh()
    older.refresh_from_db()
    newer.refresh_from_db()
    assert older.external_id == "linkedin:4012345678"
    assert newer.external_id == ""
    assert "Updated 2 posting(s)." in output
    assert "1 posting(s) left without a job id" in output

"""Applying for an existing posting: only the application form, the job as a summary."""

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.applications import services
from organizer.applications.models import Application
from organizer.jobs.models import JobPosting, TriageStatus
from tests.factories import ApplicationFactory, JobPostingFactory, stage

pytestmark = pytest.mark.django_db


def apply_url(posting: JobPosting) -> str:
    return reverse("applications:create_for_posting", args=[posting.pk])


def application_data(**overrides: Any) -> dict[str, Any]:
    data = {
        "application-stage": stage("Applied").pk,
        "application-priority": "medium",
        "application-salary_expectation_currency": "EUR",
    }
    data.update(overrides)
    return data


def test_apply_page_shows_the_job_as_summary(admin_client: Client) -> None:
    posting = JobPostingFactory.create(title="Data Engineer", city="Hamburg")
    response = admin_client.get(apply_url(posting))
    assert response.context["posting_form"] is None
    assertContains(response, "Data Engineer")
    assertContains(response, reverse("jobs:edit", args=[posting.pk]))  # "Edit the job"
    assertContains(response, f'href="{posting.get_absolute_url()}"')  # Cancel
    assertNotContains(response, 'name="posting-title"')  # no job fields


def test_apply_creates_the_application_for_this_posting(admin_client: Client) -> None:
    posting = JobPostingFactory.create(title="Data Engineer")
    response = admin_client.post(apply_url(posting), application_data())
    application = Application.objects.get()
    assertRedirects(response, application.get_absolute_url())
    assert application.posting == posting
    assert JobPosting.objects.count() == 1  # no second posting
    posting.refresh_from_db()
    assert posting.triage_status == TriageStatus.APPLIED  # set by the applications app


def test_apply_in_saved_stage_marks_the_posting_saved(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    admin_client.post(
        apply_url(posting), application_data(**{"application-stage": stage("Saved").pk})
    )
    posting.refresh_from_db()
    assert posting.triage_status == TriageStatus.SAVED


def test_apply_with_errors_saves_nothing(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    response = admin_client.post(apply_url(posting), application_data(**{"application-stage": ""}))
    assert response.status_code == 200
    assertContains(response, "This field is required.")
    assert not Application.objects.exists()


# A posting has at most one application: the existing one is opened.
def test_apply_when_an_application_exists(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    application = services.create_application(ApplicationFactory.build(posting=posting))
    response = admin_client.get(apply_url(posting), follow=True)
    assertRedirects(response, application.get_absolute_url())
    assertContains(response, "This job already has an application.")


def test_apply_to_missing_posting_is_404(admin_client: Client) -> None:
    assert (
        admin_client.get(reverse("applications:create_for_posting", args=[999])).status_code == 404
    )


def test_apply_button_in_preview_and_detail_page(admin_client: Client) -> None:
    posting = JobPostingFactory.create()
    for url in (reverse("jobs:preview", args=[posting.pk]), posting.get_absolute_url()):
        assertContains(admin_client.get(url), f'href="{apply_url(posting)}"')
    services.create_application(ApplicationFactory.build(posting=posting))
    assertNotContains(admin_client.get(posting.get_absolute_url()), 'data-action="apply"')

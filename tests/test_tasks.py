"""Tasks and follow-ups: the rules (tasks.py) and the pages."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

from organizer.applications import tasks
from organizer.applications.models import Application, EventKind, Task
from tests.factories import ApplicationFactory, TaskFactory

pytestmark = pytest.mark.django_db

LIST_URL = reverse("tasks:list")


def day(offset: int) -> date:
    return timezone.localdate() + timedelta(days=offset)


# --- The rules -------------------------------------------------------------------------------


def test_todo_groups_mix_tasks_and_follow_ups() -> None:
    late = TaskFactory.create(due_on=day(-1))
    very_late = ApplicationFactory.create(follow_up_on=day(-3))
    today = TaskFactory.create(due_on=day(0))
    later = ApplicationFactory.create(follow_up_on=day(5))
    undated = TaskFactory.create()
    TaskFactory.create(due_on=day(-9), done_at=timezone.now())  # done
    ApplicationFactory.create(follow_up_on=day(-9), closed_at=timezone.now())  # closed

    found = {
        group.title: [item.task or item.application for item in group.items]
        for group in tasks.todo_groups()
    }
    assert found == {
        "Overdue": [very_late, late],  # the oldest first
        "Today": [today],
        "Upcoming": [later],
        "No date": [undated],
    }
    assert tasks.due_count() == 3


def test_nothing_to_do() -> None:
    assert tasks.todo_groups() == []
    assert tasks.due_count() == 0


def test_set_done_keeps_the_first_time() -> None:
    task = TaskFactory.create()
    tasks.set_done(task, True)
    first = task.done_at
    tasks.set_done(task, True)
    task.refresh_from_db()
    assert task.done_at == first is not None
    tasks.set_done(task, False)
    task.refresh_from_db()
    assert task.done_at is None


def test_finish_follow_up_is_noted_once() -> None:
    application = ApplicationFactory.create(follow_up_on=day(0))
    assert tasks.finish_follow_up(application) is True
    assert tasks.finish_follow_up(application) is False
    application.refresh_from_db()
    assert application.follow_up_on is None
    assert [event.kind for event in application.events.all()] == [EventKind.FOLLOW_UP]


# --- The Tasks page ----------------------------------------------------------------------------


def test_empty_tasks_page(admin_client: Client) -> None:
    assertContains(admin_client.get(LIST_URL), "Nothing to do")


def test_tasks_page_and_sidebar_count(admin_client: Client) -> None:
    application = ApplicationFactory.create(follow_up_on=day(-1))
    TaskFactory.create(title="Call Acme", due_on=day(0), application=application)
    TaskFactory.create(title="Old one", done_at=timezone.now())
    response = admin_client.get(LIST_URL)
    for text in ("Overdue", "Call Acme", "Recently done", "Old one"):
        assertContains(response, text)
    assertContains(response, application.posting.company_display)
    assertContains(response, '2<span class="sr-only"> due</span>')


def test_the_number_of_queries_does_not_grow(admin_client: Client) -> None:
    def add_rows_and_count(rows: int) -> int:
        for _ in range(rows):
            TaskFactory.create(application=ApplicationFactory.create(follow_up_on=day(1)))
            TaskFactory.create(application=ApplicationFactory.create(), done_at=timezone.now())
        with CaptureQueriesContext(connection) as queries:
            admin_client.get(LIST_URL)
        return len(queries)

    admin_client.get(LIST_URL)  # the very first page also creates the settings row
    assert add_rows_and_count(1) == add_rows_and_count(5)


def test_tasks_need_login(client: Client) -> None:
    assert "/accounts/login/" in client.get(LIST_URL)["Location"]


# --- Actions ---------------------------------------------------------------------------------


def test_add_a_task(admin_client: Client) -> None:
    response = admin_client.post(reverse("tasks:create"), {"title": "Call", "due_on": "2026-12-11"})
    assertRedirects(response, LIST_URL)
    task = Task.objects.get()
    assert (task.title, task.due_on, task.application) == ("Call", date(2026, 12, 11), None)


def test_a_task_needs_a_title(admin_client: Client) -> None:
    response = admin_client.post(reverse("tasks:create"), {"title": ""}, follow=True)
    assertContains(response, "This field is required")
    assert not Task.objects.exists()


@pytest.mark.parametrize("closed", [False, True])
def test_add_a_task_on_the_application_page(admin_client: Client, closed: bool) -> None:
    application = ApplicationFactory.create(closed_at=timezone.now() if closed else None)
    back = f"{application.get_absolute_url()}#tasks"
    assertContains(admin_client.get(application.get_absolute_url()), f'value="{back}"')
    response = admin_client.post(
        reverse("tasks:create"), {"title": "Call", "application": application.pk, "next": back}
    )
    assert response["Location"] == back
    assert application.tasks.get().title == "Call"
    assertContains(admin_client.get(application.get_absolute_url()), "Mark as done: Call")


def test_tick_off_and_open_again(admin_client: Client) -> None:
    task = TaskFactory.create()
    url = reverse("tasks:done", args=[task.pk])
    admin_client.post(url, {"done": "1"})
    assert Task.objects.get().is_done
    admin_client.post(url, {"done": "0"})
    assert not Task.objects.get().is_done


def test_follow_up_done(admin_client: Client) -> None:
    application = ApplicationFactory.create(follow_up_on=day(0))
    url = reverse("tasks:follow_up_done", args=[application.pk])
    assertContains(admin_client.post(url, follow=True), "Follow-up noted")
    assertNotContains(admin_client.post(url, follow=True), "Follow-up noted")
    assert Application.objects.get().follow_up_on is None


def test_edit_a_task(admin_client: Client) -> None:
    task = TaskFactory.create(application=ApplicationFactory.create())
    url = reverse("tasks:edit", args=[task.pk])
    assertContains(admin_client.get(url), task.title)
    assert admin_client.post(url, {"title": ""}).status_code == 200  # shown again with the error
    response = admin_client.post(f"{url}?next=/inbox/", {"title": "New", "notes": "Ask Kim"})
    assertRedirects(response, "/inbox/")
    task.refresh_from_db()
    assert (task.title, task.notes, task.application) == ("New", "Ask Kim", None)


def test_task_form_names_the_company(admin_client: Client) -> None:
    ApplicationFactory.create(posting__title="Dev", posting__company__name="Acme")
    ApplicationFactory.create(posting__title="Solo", posting__company=None)
    response = admin_client.get(LIST_URL)
    assertContains(response, "Dev · Acme")
    assertNotContains(response, "Solo ·")


def test_delete_a_task(admin_client: Client) -> None:
    task = TaskFactory.create()
    assertRedirects(admin_client.post(reverse("tasks:delete", args=[task.pk])), LIST_URL)
    assert not Task.objects.exists()


def test_other_websites_are_not_a_way_back(admin_client: Client) -> None:
    task = TaskFactory.create()
    response = admin_client.post(
        reverse("tasks:done", args=[task.pk]), {"done": "1", "next": "https://evil.example/"}
    )
    assertRedirects(response, LIST_URL)

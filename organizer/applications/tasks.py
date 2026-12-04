"""Tasks and follow-up dates: what you have to do, and when.

Two things end up on your to-do list: tasks ("Send thank-you email") and the "Follow up on"
date of an open application. The Tasks page and the number in the sidebar show both, with
the same rules as "Follow-ups due" on the dashboard.
"""

from dataclasses import dataclass
from datetime import date

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from . import services
from .models import Application, EventKind, Task

# How many finished tasks the Tasks page shows.
RECENTLY_DONE = 10


@dataclass(frozen=True)
class TodoItem:
    """One line of the to-do list: a task, or an application to follow up (task is None)."""

    due_on: date | None
    application: Application | None
    task: Task | None = None


@dataclass(frozen=True)
class TodoGroup:
    title: str
    items: list[TodoItem]
    is_overdue: bool = False


# --- Reading -------------------------------------------------------------------------------


def open_tasks() -> QuerySet[Task]:
    return Task.objects.filter(done_at__isnull=True)


def open_follow_ups() -> QuerySet[Application]:
    return Application.objects.filter(closed_at__isnull=True, follow_up_on__isnull=False)


def due_count() -> int:
    """Tasks and follow-ups that are due today or overdue."""
    today = timezone.localdate()
    tasks = open_tasks().filter(due_on__lte=today).count()
    return tasks + open_follow_ups().filter(follow_up_on__lte=today).count()


def todo_groups() -> list[TodoGroup]:
    """Everything to do, as Overdue / Today / Upcoming / No date. Empty groups are left out."""
    items = [
        TodoItem(task.due_on, task.application, task)
        for task in open_tasks().select_related("application__posting__company")
    ]
    items += [
        TodoItem(application.follow_up_on, application)
        for application in open_follow_ups().select_related("posting__company")
    ]
    # Sorting is stable: items with the same date keep the order they have here.
    dated = sorted(((item.due_on, item) for item in items if item.due_on), key=lambda pair: pair[0])
    today = timezone.localdate()
    groups = [
        TodoGroup("Overdue", [item for due, item in dated if due < today], is_overdue=True),
        TodoGroup("Today", [item for due, item in dated if due == today]),
        TodoGroup("Upcoming", [item for due, item in dated if due > today]),
        TodoGroup("No date", [item for item in items if item.due_on is None]),
    ]
    return [group for group in groups if group.items]


def recently_done() -> QuerySet[Task]:
    tasks = Task.objects.filter(done_at__isnull=False)
    return tasks.select_related("application__posting__company").order_by("-done_at")[
        :RECENTLY_DONE
    ]


# --- Writing -------------------------------------------------------------------------------


def set_done(task: Task, done: bool) -> None:
    """Tick a task off, or open it again. Ticking it off twice keeps the first time."""
    if done == task.is_done:
        return
    task.done_at = timezone.now() if done else None
    task.save(update_fields=("done_at", "updated_at"))


@transaction.atomic
def finish_follow_up(application: Application) -> bool:
    """You followed up: clear the date and note it on the timeline.

    False when there was no date (e.g. a double click), so it is noted only once. The
    filter and the update are ONE database command, so two clicks can't both succeed.
    """
    cleared = Application.objects.filter(pk=application.pk, follow_up_on__isnull=False).update(
        follow_up_on=None
    )
    if cleared:
        services.add_event(application, kind=EventKind.FOLLOW_UP, summary="Followed up")
    return bool(cleared)
